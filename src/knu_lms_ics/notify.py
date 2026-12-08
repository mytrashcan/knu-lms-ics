"""Discord 알림 메시지 조립 + 전송.

ICS 피드가 "현재 상태"라면 이 모듈은 "바뀐 것"만 말한다:
  - 새로 생긴 과제·일정
  - 마감/시작 시각·제목·장소 변경
  - 사라진 항목(취소·삭제)
  - 마감 임박(D-24h, D-3h)
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

import httpx

from .diff import EventChange
from .models import KST, CalEvent

log = logging.getLogger(__name__)

WEBHOOK_TIMEOUT_SEC = 10
DISCORD_CONTENT_LIMIT = 1900
PREFIX = "**KNU LMS**"
ICONS = {"new": "🆕", "changed": "✏️", "removed": "🗑️"}


def _when(value: datetime | date | None) -> str:
    if value is None:
        return "시각 없음"
    if isinstance(value, datetime):
        local = value.astimezone(KST)
        return local.strftime("%m/%d(%a) %H:%M")
    return value.strftime("%m/%d(%a)")


def describe_change(change: EventChange) -> str:
    icon = ICONS.get(change.kind, "•")
    head = {
        "new": "새 항목",
        "changed": "변경",
        "removed": "삭제",
    }.get(change.kind, change.kind)
    # ICS 요약은 제출 완료 시 "✅ " 접두가 붙는다 — 그 변화는 '변경'이 아니라 '제출 완료'로 부른다.
    if change.kind == "changed" and change.fields == ("summary",) and (change.after or "").startswith("제목 ✅"):
        head, icon = "제출 완료", "✅"
    if change.kind == "changed" and change.fields == ("summary",) and (change.before or "").startswith("제목 ✅"):
        head, icon = "제출 취소", "↩️"
    line = f"{icon} **{head}** {change.summary} — {_when(change.start or change.end)}"
    if change.kind == "changed" and change.before is not None:
        line += f"\n    {change.before} → {change.after}"
    return line


def describe_reminder(ev: CalEvent, bucket: int) -> str:
    return f"⏰ **D-{bucket}h** {ev.summary} — {_when(ev.end)}"


def build_messages(
    changes: list[EventChange],
    due_events: list[tuple[CalEvent, int]],
    now: datetime,
) -> list[str]:
    """알림 본문 목록. 없으면 빈 목록(조용히 아무 것도 안 보낸다)."""
    # 새로 생긴 항목은 본문에 이미 마감이 찍혀 있으므로 같은 실행에서
    # 마감 임박 줄을 또 붙이지 않는다(30분 뒤 한 실행에서 중복처럼 보이던 문제).
    new_uids = {c.uid for c in changes if c.kind == "new"}
    due_events = [(ev, b) for ev, b in due_events if ev.uid not in new_uids]

    lines: list[str] = []
    if changes:
        lines += [describe_change(c) for c in changes]
    if due_events:
        lines += [describe_reminder(ev, b) for ev, b in due_events]
    if not lines:
        return []

    stamp = now.astimezone(KST).strftime("%m/%d %H:%M")
    counts = {k: sum(1 for c in changes if c.kind == k) for k in ("new", "changed", "removed")}
    parts = [f"{v}{ICONS[k]}" for k, v in counts.items() if v]
    if due_events:
        parts.append(f"{len(due_events)}⏰")
    header = f"{PREFIX} · {stamp} — " + " ".join(parts) if parts else f"{PREFIX} · {stamp}"

    return _chunk([header, *lines])


def _chunk(lines: list[str]) -> list[str]:
    chunks: list[str] = []
    current = ""
    for line in lines:
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > DISCORD_CONTENT_LIMIT:
            if current:
                chunks.append(current)
            current = line[:DISCORD_CONTENT_LIMIT]
            continue
        current = candidate
    if current:
        chunks.append(current)
    return chunks


def send(webhook_url: str | None, messages: list[str], transport: httpx.BaseTransport | None = None) -> bool:
    """알림 전송. 웹훅이 없으면 로그로만 남기고 성공 처리(개인 사용 편의)."""
    if not messages:
        return True
    if not webhook_url:
        log.warning("ALERT_WEBHOOK_URL 미설정: 알림 %d건을 로그로만 남김", len(messages))
        for m in messages:
            log.info("%s", m.replace("\n", " | "))
        return True
    try:
        with httpx.Client(timeout=WEBHOOK_TIMEOUT_SEC, transport=transport) as client:
            for message in messages:
                resp = client.post(webhook_url, json={"content": message[:DISCORD_CONTENT_LIMIT]})
                if resp.status_code >= 300:
                    log.error("Discord 알림 전송 실패 (HTTP %s)", resp.status_code)
                    return False
    except httpx.HTTPError as e:
        log.error("Discord 알림 전송 실패 (%s)", type(e).__name__)
        return False
    return True
