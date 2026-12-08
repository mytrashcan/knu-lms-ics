from datetime import datetime, timezone

from knu_lms_ics.diff import EventChange
from knu_lms_ics.notify import build_messages

NOW = datetime(2026, 10, 1, 3, 0, tzinfo=timezone.utc)


def test_submitted_shows_as_done_not_changed():
    change = EventChange(
        "changed", "u", "✅ [과제] 운영체제 - HW1", fields=("summary",),
        before="제목 [과제] 운영체제 - HW1", after="제목 ✅ [과제] 운영체제 - HW1",
    )
    (msg,) = build_messages([change], [], NOW)
    assert "제출 완료" in msg and "변경" not in msg


def test_unsubmitted_shows_as_reverted():
    change = EventChange(
        "changed", "u", "[과제] 운영체제 - HW1", fields=("summary",),
        before="제목 ✅ [과제] 운영체제 - HW1", after="제목 [과제] 운영체제 - HW1",
    )
    (msg,) = build_messages([change], [], NOW)
    assert "제출 취소" in msg
