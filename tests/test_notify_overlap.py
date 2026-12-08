from datetime import datetime, timedelta, timezone

from knu_lms_ics.diff import EventChange
from knu_lms_ics.models import CalEvent
from knu_lms_ics.notify import build_messages

NOW = datetime(2026, 10, 1, 3, 0, tzinfo=timezone.utc)


def test_reminder_suppressed_for_event_also_reported_as_new():
    ev = CalEvent("canvas-assignment-1@x", "[과제] 운영체제 - HW1", NOW, NOW + timedelta(hours=20))
    change = EventChange("new", ev.uid, ev.summary, start=ev.start, end=ev.end)
    (msg,) = build_messages([change], [(ev, 24)], NOW)
    assert "새 항목" in msg
    assert "D-24h" not in msg


def test_reminder_kept_for_untouched_event():
    new_ev = CalEvent("canvas-assignment-1@x", "A", NOW, NOW + timedelta(hours=20))
    old_ev = CalEvent("canvas-assignment-2@x", "B", NOW, NOW + timedelta(hours=2))
    change = EventChange("new", new_ev.uid, new_ev.summary, start=new_ev.start, end=new_ev.end)
    (msg,) = build_messages([change], [(old_ev, 3)], NOW)
    assert "D-3h" in msg


def test_only_reminders_message_still_has_header():
    ev = CalEvent("u", "B", NOW, NOW + timedelta(hours=2))
    (msg,) = build_messages([], [(ev, 3)], NOW)
    assert msg.startswith("**KNU LMS**")
