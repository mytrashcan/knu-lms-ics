from datetime import datetime, timedelta, timezone

from knu_lms_ics.diff import consumed_buckets, reminders
from knu_lms_ics.models import CalEvent

NOW = datetime(2026, 10, 1, 3, 0, tzinfo=timezone.utc)


def ev(hours):
    return CalEvent("u", "x", NOW, NOW + timedelta(hours=hours))


def test_tightest_bucket_wins_when_several_match():
    # 마감이 2시간 뒤면 24h·3h 둘 다 만족 — 급한 3h 만 알린다
    (_, bucket), = reminders([ev(2)], {}, NOW, (24, 3))
    assert bucket == 3


def test_long_lead_uses_widest_bucket():
    (_, bucket), = reminders([ev(20)], {}, NOW, (24, 3))
    assert bucket == 24


def test_already_sent_tightest_does_not_refire_wider():
    e = ev(2)
    sent = {e.uid: {"due": (e.end).isoformat(), "buckets": [3]}}
    assert reminders([e], sent, NOW, (24, 3)) == []


def test_consumed_buckets_marks_all_matching():
    assert consumed_buckets(ev(2), NOW, (24, 3)) == [3, 24]
    assert consumed_buckets(ev(20), NOW, (24, 3)) == [24]
    assert consumed_buckets(ev(0.5), NOW, (24, 3)) == [3, 24]
