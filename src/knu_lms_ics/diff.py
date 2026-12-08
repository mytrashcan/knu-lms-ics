"""이벤트 스냅샷 비교 — 무엇이 새로 생기고, 바뀌고, 사라졌는지 계산한다.

ICS 피드는 매번 전체를 다시 만들지만, Discord 알림은 **변화분만** 보내야
쓸 만한 도구가 된다. 이 모듈이 그 판정을 맡고, IO는 하지 않는다(순수 함수).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from .models import KST, CalEvent

# 같은 마감을 가리키는 시각 차이 허용 오차 — 초 단위 흔들림 무시
TIME_EPSILON = timedelta(seconds=1)

TRACKED_FIELDS = ("summary", "start", "end", "location")
FIELD_LABELS = {"summary": "제목", "start": "시작", "end": "마감/종료", "location": "장소"}


@dataclass(frozen=True)
class EventChange:
    kind: str  # new | changed | removed
    uid: str
    summary: str
    fields: tuple[str, ...] = ()
    start: datetime | date | None = None
    end: datetime | date | None = None
    before: str | None = None
    after: str | None = None


def to_iso(value: datetime | date | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    return value.isoformat()


def from_iso(value: str | None) -> datetime | date | None:
    if not value:
        return None
    if "T" in value:
        return datetime.fromisoformat(value)
    return date.fromisoformat(value)


def event_end(ev: CalEvent) -> datetime:
    """정렬·비교용 종료 시각. 종일 일정은 그날 00:00 KST로 본다."""
    if isinstance(ev.end, datetime):
        return ev.end
    return datetime.combine(ev.end, time.min, KST)


def snapshot(events: list[CalEvent]) -> dict[str, dict]:
    return {
        ev.uid: {
            "summary": ev.summary,
            "start": to_iso(ev.start),
            "end": to_iso(ev.end),
            "location": ev.location,
            "kind": ev.uid.split("-", 2)[1] if ev.uid.count("-") >= 2 else "",
        }
        for ev in events
    }


def _same(a: str | None, b: str | None, field: str) -> bool:
    if a == b:
        return True
    if field in ("start", "end"):
        da, db = from_iso(a), from_iso(b)
        if isinstance(da, datetime) and isinstance(db, datetime):
            return abs(da - db) <= TIME_EPSILON
    return False


def _is_past(ev_end: datetime | date | None, now: datetime) -> bool:
    if ev_end is None:
        return False
    if isinstance(ev_end, date) and not isinstance(ev_end, datetime):
        ev_end = datetime.combine(ev_end, time.min, KST)
    if ev_end.tzinfo is None:
        ev_end = ev_end.replace(tzinfo=timezone.utc)
    # 이미 끝난 일정의 수정·삭제는 알리지 않는다(할 수 있는 게 없는 소음).
    return ev_end < now


def diff(prev: dict[str, dict], events: list[CalEvent], now: datetime) -> list[EventChange]:
    """이전 스냅샷 대비 변화 목록. 첫 실행(prev 비어 있음)은 baseline으로 보고 빈 목록."""
    if not prev:
        return []
    current = snapshot(events)
    changes: list[EventChange] = []

    for ev in events:
        row = current[ev.uid]
        if _is_past(event_end(ev), now):
            continue
        old = prev.get(ev.uid)
        if old is None:
            changes.append(EventChange("new", ev.uid, ev.summary, start=ev.start, end=ev.end))
            continue
        fields = tuple(f for f in TRACKED_FIELDS if not _same(old.get(f), row.get(f), f))
        if fields:
            changes.append(EventChange(
                "changed", ev.uid, ev.summary, fields=fields, start=ev.start, end=ev.end,
                before=_describe(old, fields), after=_describe(row, fields),
            ))

    for uid, old in prev.items():
        if uid in current:
            continue
        end = from_iso(old.get("end"))
        if isinstance(end, date) and not isinstance(end, datetime):
            end = datetime.combine(end, time.min, KST)
        if end is None or _is_past(end, now):
            continue
        changes.append(EventChange("removed", uid, old.get("summary") or uid, end=end))

    changes.sort(key=lambda c: (c.start is None, _sort_key(c), c.uid))
    return changes


def _sort_key(change: EventChange) -> datetime:
    if isinstance(change.start, datetime):
        return change.start
    if isinstance(change.start, date):
        return datetime.combine(change.start, time.min, KST)
    if isinstance(change.end, datetime):
        return change.end
    if isinstance(change.end, date):
        return datetime.combine(change.end, time.min, KST)
    return datetime.max.replace(tzinfo=KST)


def _describe(row: dict, fields: tuple[str, ...]) -> str:
    parts = []
    for f in fields:
        value = row.get(f)
        if f in ("start", "end"):
            parsed = from_iso(value)
            value = _human(parsed)
        parts.append(f"{FIELD_LABELS.get(f, f)} {value or '-'}")
    return ", ".join(parts)


def _human(value: datetime | date | str | None) -> str:
    if isinstance(value, datetime):
        return value.astimezone(KST).strftime("%m/%d %H:%M")
    if isinstance(value, date):
        return value.strftime("%m/%d")
    return str(value or "-")


def is_submitted(ev: CalEvent) -> bool:
    """ICS 요약의 `✅ ` 접두가 제출 완료 표시다(collect.py 의 SUBMITTED_MARK).

    플래너가 주는 제출 여부를 이벤트로 옮길 때 유일한 채널이 요약 문자열이라 여기서 판정한다.
    """
    return ev.summary.startswith("✅ ")


def due_buckets(ev: CalEvent, now: datetime, buckets: tuple[int, ...]) -> list[int]:
    """지금 시점에 '마감 임박' 구간에 들어온 버킷들(예: 24시간 전, 3시간 전)."""
    if is_submitted(ev):
        return []  # 이미 낸 과제를 "곧 마감"이라고 재촉하지 않는다
    remaining = event_end(ev) - now
    if remaining.total_seconds() <= 0:
        return []
    hit = [b for b in buckets if remaining <= timedelta(hours=b)]
    return sorted(hit)


def reminders(
    events: list[CalEvent], sent: dict[str, dict], now: datetime, buckets: tuple[int, ...]
) -> list[tuple[CalEvent, int]]:
    """아직 안 보낸 마감 임박 알림 — 가장 좁은(급한) 구간 하나만.

    마감이 3시간 남았으면 D-24h 도 조건을 만족하지만 그걸 보내면 의미가 없다
    (이미 늦었다는 사실만 알려줌). 그래서 통과한 구간 중 **가장 좁은 것**만 고르고,
    발송 후에는 통과한 모든 구간을 소비 처리한다.
    """
    out: list[tuple[CalEvent, int]] = []
    for ev in events:
        due = to_iso(event_end(ev))
        mark = sent.get(ev.uid) or {}
        already = list(mark.get("buckets") or []) if mark.get("due") == due else []
        hit = due_buckets(ev, now, buckets)
        if not hit:
            continue
        tightest = hit[0]
        if tightest not in already:
            out.append((ev, tightest))
    return out


def in_quiet_hours(now: datetime, quiet_hours: tuple[int, int] | None) -> bool:
    """Asia/Seoul 기준 조용 시간 판정. `(23, 8)` 은 자정을 넘어가는 구간을 뜻한다."""
    if not quiet_hours:
        return False
    start, end = quiet_hours
    hour = now.astimezone(KST).hour
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


def consumed_buckets(ev: CalEvent, now: datetime, buckets: tuple[int, ...]) -> list[int]:
    """이 시점에 의미가 없어진(더 이상 알릴 필요 없는) 구간들까지 함께 소비 처리한다."""
    return due_buckets(ev, now, buckets)


def update_reminders(sent: dict[str, dict], events: list[CalEvent], now: datetime) -> dict[str, dict]:
    """현재 이벤트 기준으로 알림 기록을 정리한다(사라진 이벤트 제거, 마감 변경 시 초기화)."""
    live = {ev.uid: to_iso(event_end(ev)) for ev in events}
    pruned: dict[str, dict] = {}
    for uid, due in live.items():
        old = sent.get(uid) or {}
        if old.get("due") == due:
            pruned[uid] = {"due": due, "buckets": list(old.get("buckets") or [])}
    return pruned
