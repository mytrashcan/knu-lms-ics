import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .alert import Alerter
from .canvas import CanvasClient, CanvasError
from .collect import Collected, collect_all
from .extract import build_extractors
from .extract.base import AnnouncementOutcome
from .extract.runner import ExtractionRunner, Usage
from .diff import (
    EventChange, consumed_buckets, diff, event_end, in_quiet_hours, reminders, snapshot, to_iso, update_reminders,
)
from .digest import build_digest, digest_due
from .llm import build_backend
from .llm.base import LLMError
from .feed import FeedError, build_calendar, remove_stale, validate, write_atomic
from .models import CalEvent, KST
from .notify import build_messages, send
from .overrides import OverridesError, apply_overrides, load_overrides
from .settings import DEFAULT_FAILURE_ALERT_THRESHOLD, ConfigError, Settings, load_config
from .state import State

log = logging.getLogger(__name__)


@dataclass
class RunResult:
    model: str
    effort: str | None
    errors: list[str] = field(default_factory=list)
    collected: Collected | None = None
    events: list[CalEvent] = field(default_factory=list)
    outcomes: list[AnnouncementOutcome] = field(default_factory=list)
    override_warnings: list[str] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    completed: bool = False
    # Discord 알림: 이번 실행에서 보낸(또는 dry-run에서 보낼 예정인) 변화
    changes: list[EventChange] = field(default_factory=list)
    due_soon: list[tuple[CalEvent, int]] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)
    digest: str | None = None
    provider: str = "none"

    @property
    def ok(self) -> bool:
        return self.completed and not self.errors


def _build_llm(settings: Settings):
    """설정된 provider 로 LLM 백엔드를 만든다. 실패해도 수집·피드는 계속 진행한다."""
    try:
        backend = build_backend(settings.llm_provider, settings.exam_model, settings.exam_effort)
    except LLMError as e:
        log.warning("LLM 백엔드 없음(%s): 시험 추출을 건너뛰고 캐시된 결과만 씀 — %s",
                    settings.llm_provider, e)
        return None
    log.info("LLM 백엔드: %s / %s", backend.provider, backend.model)
    return backend


def _notify(settings: Settings, state: State, result: RunResult, now: datetime) -> None:
    """Discord 알림 발송 + 상태 갱신. 전송 실패 시 기록을 남기지 않아 다음 실행에 재시도한다.

    알림은 두 종류다: 변화 알림(messages)과 아침 요약(digest). 어느 하나라도 실패하면
    스냅샷·요약 날짜를 갱신하지 않으므로 다음 실행에서 그대로 재시도된다.
    """
    if not state.events:
        # 첫 실행은 기준선만 저장한다(알림 폭발 방지). 요약은 보낼 수 있다(기준선과 무관).
        state.events = snapshot(result.events)
        log.info("첫 실행: 이벤트 %d개를 기준선으로 저장", len(result.events))
        if result.digest:
            _send_digest(settings, state, result, now)
        return
    if not result.messages and not result.digest:
        state.events = snapshot(result.events)
        state.reminders = update_reminders(state.reminders, result.events, now)
        return
    if result.messages and not send(settings.notify_webhook_url, result.messages):
        log.error("Discord 알림 전송 실패: 다음 실행에서 재시도")
        return
    log.info("Discord 알림 %d건 전송 (변화 %d, 임박 %d)",
             len(result.messages), len(result.changes), len(result.due_soon))
    state.events = snapshot(result.events)
    state.reminders = update_reminders(state.reminders, result.events, now)
    for ev, bucket in result.due_soon:
        entry = state.reminders.setdefault(ev.uid, {"due": to_iso(event_end(ev)), "buckets": []})
        due = to_iso(event_end(ev))
        if entry.get("due") != due:
            entry["buckets"] = []
        entry["due"] = due
        # 통과한 모든 구간을 소비 처리한다(D-3h 를 보낸 뒤 D-24h 가 또 나가지 않도록).
        for done in consumed_buckets(ev, now, settings.remind_hours):
            if done not in entry["buckets"]:
                entry["buckets"].append(done)
    if result.digest:
        _send_digest(settings, state, result, now)


def _send_digest(settings: Settings, state: State, result: RunResult, now: datetime) -> None:
    """아침 요약 전송. 성공해야만 '오늘 보냄'을 기록한다."""
    if not result.digest:
        return
    if not send(settings.notify_webhook_url, [result.digest]):
        log.error("아침 요약 전송 실패: 다음 실행에서 재시도")
        return
    state.data["digest_last_sent"] = now.astimezone(KST).date().isoformat()
    log.info("아침 요약 전송")


def run_once(
    settings: Settings, *, dry_run: bool, model: str, effort: str | None, now: datetime | None = None
) -> RunResult:
    # now 는 테스트 주입용. 운영 경로에서는 항상 현재 시각을 쓴다.
    now = now or datetime.now(timezone.utc)
    result = RunResult(model=model, effort=effort)
    state = State.load(settings.data_dir)
    threshold = DEFAULT_FAILURE_ALERT_THRESHOLD
    try:
        cfg = load_config(settings.config_path)
        threshold = cfg.failure_alert_threshold
        overrides = load_overrides(settings.overrides_path)
        with CanvasClient(settings.canvas_base_url, settings.canvas_token) as canvas:
            collected = collect_all(canvas, settings.canvas_base_url, cfg, now, settings.uid_domain)
        result.collected = collected
        client = _build_llm(settings)
        result.provider = getattr(client, "provider", "none")
        runner = ExtractionRunner(
            client, model, effort, build_extractors(cfg, settings.uid_domain), state.extract_cache, write_cache=not dry_run
        )
        extracted, result.outcomes, extract_errors = runner.run(
            collected.announcements, {c.id: c for c in collected.courses}
        )
        result.usage = runner.usage
        result.errors += extract_errors
        result.events, result.override_warnings = apply_overrides(collected.events + extracted, overrides, settings.uid_domain)

        # 변화분 계산은 수집이 성공했을 때만 의미가 있다(실패 시 상태를 건드리지 않는다).
        result.changes = diff(state.events, result.events, now)
        result.due_soon = reminders(result.events, state.reminders, now, settings.remind_hours)
        # 조용 시간에는 임박 알림만 보류한다. due_soon 을 비워 두면 _notify 가 발송 기록을 남기지 않으므로
        # 조용 시간이 끝난 첫 실행에서 같은 임박 알림이 정상적으로 나간다(변화 알림은 그대로 보낸다).
        if in_quiet_hours(now, settings.quiet_hours):
            result.due_soon = []
        result.messages = build_messages(result.changes, result.due_soon, now)
        # 아침 요약: 변화 알림과 별개로, 그날 마감이 있으면 한 번 더 알린다.
        if digest_due(state, now, settings.digest_at):
            result.digest = build_digest(result.events, now)
        if not dry_run:
            _notify(settings, state, result, now)

        if not dry_run:
            filename = f"{settings.feed_token}.ics"
            data = build_calendar(result.events, now)
            validate(data, result.events)
            write_atomic(settings.out_dir, filename, data)
            removed = remove_stale(settings.out_dir, filename)
            if removed:
                log.info("이전 피드 파일 %d개 삭제", removed)
            log.info("피드 갱신: 이벤트 %d개", len(result.events))
        result.completed = True
    except CanvasError as e:
        result.errors.append(f"Canvas 수집 실패, 기존 피드 유지: {e}")
    except (ConfigError, OverridesError) as e:
        result.errors.append(f"설정 오류, 기존 피드 유지: {e}")
    except (FeedError, OSError) as e:
        result.errors.append(f"피드 쓰기 실패, 기존 피드 유지: {e}")
    except Exception as e:
        log.exception("예상하지 못한 오류")
        result.errors.append(f"예상하지 못한 오류, 기존 피드 유지: {type(e).__name__}")
    u = result.usage
    log.info(
        "LLM 사용량: 호출 %d회, 입력 %d, 출력 %d, 캐시 읽기 %d, 캐시 쓰기 %d (provider %s, 모델 %s, effort %s)",
        u.calls, u.input_tokens, u.output_tokens, u.cache_read_tokens, u.cache_write_tokens,
        settings.llm_provider, model, effort,
    )
    for err in result.errors:
        log.error(err)
    if not dry_run:
        Alerter(settings.alert_webhook_url, threshold).record(state, result.errors)
        state.save()
    return result
