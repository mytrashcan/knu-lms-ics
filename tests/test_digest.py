from datetime import date, datetime, timedelta, timezone

from knu_lms_ics.digest import build_digest, digest_due, is_digest_time, sections
from knu_lms_ics.models import KST, CalEvent
from knu_lms_ics.state import State

# KST 2026-10-05 08:05
NOW = datetime(2026, 10, 4, 23, 5, tzinfo=timezone.utc)


def ev(uid, summary, due):
    return CalEvent(uid, summary, due - timedelta(minutes=30), due)


def at(day, hour, minute=0):
    return datetime.combine(date(2026, 10, day), datetime.min.time(), KST).replace(hour=hour, minute=minute)


def test_is_digest_time_window():
    assert is_digest_time(NOW, (8, 0)) is True
    assert is_digest_time(datetime(2026, 10, 4, 23, 40, tzinfo=timezone.utc), (8, 0)) is False  # 08:40
    assert is_digest_time(datetime(2026, 10, 4, 22, 0, tzinfo=timezone.utc), (8, 0)) is False  # 07:00
    assert is_digest_time(NOW, None) is False


def test_sections_bucket_by_day():
    events = [
        ev("a", "오늘 과제", at(5, 18)),
        ev("b", "내일 과제", at(6, 9)),
        ev("c", "다음주 과제", at(9, 9)),
    ]
    buckets = sections(events, NOW)
    assert [b.label for b in buckets] == ["오늘", "내일", "이번 주"]
    assert [e.uid for e in buckets[0].events] == ["a"]
    assert [e.uid for e in buckets[2].events] == ["c"]


def test_submitted_and_past_are_excluded():
    events = [
        ev("a", "✅ 이미 낸 과제", at(5, 18)),
        ev("b", "지난 과제", at(3, 9)),
        ev("c", "낼 과제", at(5, 23)),
    ]
    buckets = sections(events, NOW)
    assert [e.uid for b in buckets for e in b.events] == ["c"]


def test_no_due_means_no_message():
    assert build_digest([], NOW) is None
    assert build_digest([ev("a", "지난", at(1, 9))], NOW) is None


def test_digest_body_lists_events():
    body = build_digest([ev("a", "[과제] 운영체제 - HW1", at(5, 18))], NOW)
    assert body.startswith("**KNU LMS 아침 요약**")
    assert "오늘" in body and "HW1" in body


def test_digest_due_once_per_day(tmp_path):
    state = State.load(tmp_path)
    assert digest_due(state, NOW, (8, 0)) is True
    state.data["digest_last_sent"] = "2026-10-05"
    assert digest_due(state, NOW, (8, 0)) is False
    assert digest_due(state, NOW, None) is False
