from datetime import datetime, timedelta, timezone

from knu_lms_ics.diff import EventChange
from knu_lms_ics.models import KST, CalEvent
from knu_lms_ics.notify import build_messages, describe_change, send

NOW = datetime(2026, 10, 1, 3, 0, tzinfo=timezone.utc)


def test_no_changes_no_messages():
    assert build_messages([], [], NOW) == []


def test_new_change_message():
    change = EventChange("new", "u", "[과제] 운영체제 - HW1", start=NOW, end=NOW + timedelta(hours=2))
    (msg,) = build_messages([change], [], NOW)
    assert "새 항목" in msg and "HW1" in msg


def test_changed_shows_before_after():
    change = EventChange("changed", "u", "HW1", fields=("end",), before="마감/종료 10/03 12:00", after="마감/종료 10/04 12:00")
    (msg,) = build_messages([change], [], NOW)
    assert "→" in msg


def test_reminder_message_has_bucket():
    ev = CalEvent("u", "[과제] HW1", NOW, NOW + timedelta(hours=2))
    (msg,) = build_messages([], [(ev, 3)], NOW)
    assert "D-3h" in msg


def test_long_batch_is_chunked_under_limit():
    changes = [EventChange("new", f"u{i}", "x" * 60, start=NOW) for i in range(60)]
    msgs = build_messages(changes, [], NOW)
    assert len(msgs) > 1 and all(len(m) <= 1900 for m in msgs)


def test_send_without_webhook_is_not_failure():
    assert send(None, ["x"]) is True
