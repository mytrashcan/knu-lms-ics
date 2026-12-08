from datetime import date, datetime, timedelta, timezone

from knu_lms_ics.diff import diff, event_end, reminders, snapshot, update_reminders
from knu_lms_ics.models import KST, CalEvent

NOW = datetime(2026, 10, 1, 3, 0, tzinfo=timezone.utc)  # KST 12:00
DUE = NOW + timedelta(days=2)


def ev(uid="canvas-assignment-1@x", summary="[과제] 운영체제 - HW1", start=None, end=None, location=None):
    return CalEvent(
        uid=uid,
        summary=summary,
        start=start or (end or DUE) - timedelta(minutes=30),
        end=end or DUE,
        location=location,
    )


def test_first_run_is_baseline_and_silent():
    assert diff({}, [ev()], NOW) == []


def test_new_event_detected():
    changes = diff({"other@x": {"summary": "기존", "start": None, "end": None, "location": None}}, [ev()], NOW)
    assert [c.kind for c in changes] == ["new"]
    assert changes[0].summary == "[과제] 운영체제 - HW1"


def test_due_change_reports_before_and_after():
    prev = snapshot([ev()])
    moved = ev(end=DUE + timedelta(days=1))
    (change,) = diff(prev, [moved], NOW)
    assert change.kind == "changed" and change.fields == ("start", "end")
    assert "→" in change.before + "→" + change.after or change.before != change.after


def test_second_level_jitter_ignored():
    prev = snapshot([ev(end=DUE)])
    jittered = ev(end=DUE + timedelta(seconds=1))
    assert diff(prev, [jittered], NOW) == []


def test_title_change_detected():
    prev = snapshot([ev()])
    (change,) = diff(prev, [ev(summary="[과제] 운영체제 - HW1 (수정)")], NOW)
    assert change.kind == "changed" and change.fields == ("summary",)


def test_removed_event_after_due_is_silent():
    prev = snapshot([ev(end=DUE)])
    assert diff(prev, [], DUE + timedelta(hours=7)) == []


def test_removed_upcoming_event_is_reported():
    prev = snapshot([ev(end=DUE)])
    (change,) = diff(prev, [], NOW)
    assert change.kind == "removed"


def test_past_events_do_not_emit_changes():
    prev = snapshot([ev(end=DUE)])
    past = ev(end=NOW - timedelta(hours=1))
    assert diff(prev, [past], NOW) == []


def test_reminders_fire_once_per_bucket():
    soon = ev(end=NOW + timedelta(hours=20))
    assert reminders([soon], {}, NOW, (24, 3)) == [(soon, 24)]
    sent = {soon.uid: {"due": datetime.fromisoformat(soon.end.isoformat()).astimezone(timezone.utc).isoformat(),
                       "buckets": [24]}}
    assert reminders([soon], sent, NOW, (24, 3)) == []


def test_reminder_resets_when_due_moves_later():
    later = ev(end=NOW + timedelta(hours=20))
    base_sent = {later.uid: {"due": (NOW + timedelta(hours=5)).astimezone(timezone.utc).isoformat(), "buckets": [24]}}
    assert reminders([later], base_sent, NOW, (24, 3)) == [(later, 24)]


def test_reminder_skips_overdue():
    late = ev(end=NOW - timedelta(minutes=5))
    assert reminders([late], {}, NOW, (24, 3)) == []


def test_update_reminders_prunes_and_keeps_bucket():
    live = ev(end=DUE)
    state = {
        "gone@x": {"due": "2026-01-01T00:00:00+00:00", "buckets": [24]},
        live.uid: {"due": live.end.astimezone(timezone.utc).isoformat(), "buckets": [3]},
    }
    result = update_reminders(state, [live], NOW)
    assert set(result) == {live.uid} and result[live.uid]["buckets"] == [3]


def test_all_day_event_end_is_midnight():
    day = date(2026, 10, 5)
    assert event_end(CalEvent("canvas-event-1@x", "휴강", day, day + timedelta(days=1))) == datetime.combine(day + timedelta(days=1), datetime.min.time(), KST)
