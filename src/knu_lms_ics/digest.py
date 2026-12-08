"""아침 요약 — 하루 한 번, 변화가 없어도 마감 현황을 보낸다.

변화 알림(diff)만 있으면 "조용한 날 = 할 일 없음"으로 읽히지만 실제로는
내일 마감이 있는데도 아무 말이 없을 수 있다. 이 모듈이 그 구멍을 막는다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from .diff import event_end, is_submitted
from .models import KST, CalEvent

DAY_WINDOW = timedelta(hours=24)
WEEK_WINDOW = timedelta(days=7)
LIMIT_PER_SECTION = 10


@dataclass(frozen=True)
class DueBucket:
    label: str
    events: list[CalEvent]


def is_digest_time(now: datetime, digest_at: tuple[int, int] | None) -> bool:
    """digest_at 시각이 지났는지는 호출자(state)가 판단하고, 여기선 시각대만 본다."""
    if not digest_at:
        return False
    hour, minute = digest_at
    local = now.astimezone(KST)
    target = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return target <= local < target + timedelta(minutes=30)


def _day_key(ev: CalEvent) -> date:
    return event_end(ev).astimezone(KST).date() if isinstance(ev.end, datetime) else ev.end


def sections(events: list[CalEvent], now: datetime, unsubmitted_only: bool = True) -> list[DueBucket]:
    """오늘 마감 / 내일 마감 / 이번 주 마감 으로 나눈다(끝난 것·낸 과제는 제외).

    ICS 요약은 제출 완료 시 "✅ " 접두가 붙으므로 그것으로 판정한다(별도 플래그 없음).
    """
    today = now.astimezone(KST).date()
    live = [
        ev for ev in events
        if event_end(ev) > now and not (unsubmitted_only and is_submitted(ev))
    ]
    live.sort(key=lambda ev: event_end(ev))

    def pick(start: date, end: date) -> list[CalEvent]:
        return [ev for ev in live if start <= _day_key(ev) <= end][:LIMIT_PER_SECTION]

    tomorrow = today + timedelta(days=1)
    week_end = today + timedelta(days=7)
    out: list[DueBucket] = []
    for label, start, end in (
        ("오늘", today, today),
        ("내일", tomorrow, tomorrow),
        ("이번 주", tomorrow + timedelta(days=1), week_end),
    ):
        picked = pick(start, end)
        if picked:
            out.append(DueBucket(label, picked))
    return out


def build_digest(events: list[CalEvent], now: datetime, unsubmitted_only: bool = True) -> str | None:
    """요약 본문. 마감 예정이 하나도 없으면 None(그날은 조용히 넘어간다).

    unsubmitted_only: ICS 요약이 "✅ "로 시작하면 이미 제출한 과제라 목록에서 뺀다.
    """
    buckets = sections(events, now, unsubmitted_only=unsubmitted_only)
    if not buckets:
        return None
    stamp = now.astimezone(KST)
    total = sum(len(b.events) for b in buckets)
    lines = [f"**KNU LMS 아침 요약** · {stamp:%m/%d} — {total}건"]
    for bucket in buckets:
        lines.append(f"\n__{bucket.label}__")
        for ev in bucket.events:
            due = event_end(ev).astimezone(KST)
            when = due.strftime("%H:%M") if _day_key(ev) == stamp.date() else due.strftime("%m/%d %a")
            lines.append(f"• {when} {ev.summary}")
    return "\n".join(lines)


def digest_due(state, now: datetime, digest_at: tuple[int, int] | None) -> bool:
    """오늘 아침 요약을 아직 안 보냈는지. 보냈으면 state 에 날짜를 남긴다(전송 성공 후)."""
    if not is_digest_time(now, digest_at):
        return False
    today = now.astimezone(KST).date().isoformat()
    return str(state.data.get("digest_last_sent") or "") != today
