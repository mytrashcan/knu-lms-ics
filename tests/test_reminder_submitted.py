from datetime import datetime, timedelta, timezone

from knu_lms_ics.diff import due_buckets, is_submitted, reminders
from knu_lms_ics.models import CalEvent

NOW = datetime(2026, 10, 1, 3, 0, tzinfo=timezone.utc)


def ev(summary, hours=20):
    return CalEvent("u", summary, NOW + timedelta(hours=hours) - timedelta(minutes=30), NOW + timedelta(hours=hours))


def test_submitted_assignment_gets_no_reminder():
    assert reminders([ev("✅ [과제] 운영체제 - HW1")], {}, NOW, (24, 3)) == []


def test_unsubmitted_still_reminded():
    assert reminders([ev("[과제] 운영체제 - HW1")], {}, NOW, (24, 3)) != []


def test_due_buckets_skip_submitted():
    assert due_buckets(ev("✅ [과제] HW1", 2), NOW, (24, 3)) == []


def test_is_submitted_reads_prefix_only():
    assert is_submitted(ev("✅ [과제] HW1")) is True
    assert is_submitted(ev("[과제] HW1")) is False
    assert is_submitted(ev("✅[과제] HW1")) is False  # 공백 없으면 다른 문자열
