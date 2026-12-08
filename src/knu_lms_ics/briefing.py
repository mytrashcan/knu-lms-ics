"""과제 브리핑 / 제출 준비 알림.

두 가지만 한다:
  - 브리핑: 새 과제가 뜨면 "무엇을 언제까지 어떤 형식으로 내는지" 한 메시지로 정리
  - 제출 준비: 마감이 가까운데 아직 안 낸 과제의 **제출 페이지 링크와 파일 경로**를 준다

제출은 하지 않는다. Canvas 제출 API는 되돌릴 수 없고(재제출 제한 과목이 있음),
대리 제출은 사용자 계정에 리스크가 남는다. 링크와 경로까지만 준비한다.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .htmltext import html_to_text
from .models import KST, Assignment, Attachment, Course, submission_label

SUMMARY_CHARS = 400
DUE_SOON = timedelta(hours=12)
TAG = re.compile(r"<[^>]+>")

def _when(due: datetime | None) -> str:
    if due is None:
        return "마감 없음"
    return due.astimezone(KST).strftime("%m/%d(%a) %H:%M")


def _summary(assignment: Assignment) -> str:
    text = html_to_text(assignment.description_html) if assignment.description_html else ""
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return ""
    return text[:SUMMARY_CHARS] + ("…" if len(text) > SUMMARY_CHARS else "")


def _submission_label(assignment: Assignment) -> str:
    return submission_label(assignment.submission_types)


def brief(assignment: Assignment, course: Course, folder: Path | None = None, now: datetime | None = None) -> str:
    """과제 하나를 디스코드 한 블록으로. 폴더가 있으면 정리된 위치도 함께 알린다."""
    now = now or datetime.now(timezone.utc)
    lines = [f"📋 **새 과제** · {course.display_name} · {assignment.name}"]
    head = f"    마감 {_when(assignment.due_at)}"
    if assignment.due_at:
        left = assignment.due_at - now
        head += f" (남은 {left.days}일 {left.seconds // 3600}시간)" if left.total_seconds() > 0 else " (지남)"
    lines.append(head)
    facts = [f"제출 {_submission_label(assignment)}", f"배점 {assignment.points_possible if assignment.points_possible is not None else '-'}"]
    if assignment.allowed_extensions:
        facts.append("허용 " + ", ".join(assignment.allowed_extensions))
    lines.append("    " + " · ".join(facts))
    summary = _summary(assignment)
    if summary:
        lines.append(f"    {summary}")
    if assignment.attachments:
        names = ", ".join(a.filename for a in assignment.attachments[:5])
        more = f" 외 {len(assignment.attachments) - 5}개" if len(assignment.attachments) > 5 else ""
        lines.append(f"    첨부 {names}{more}")
    if folder is not None:
        lines.append(f"    저장 {folder}")
    if assignment.html_url:
        lines.append(f"    [LMS 열기]({assignment.html_url})")
    return "\n".join(lines)


def submission_ready(
    assignment: Assignment, course: Course, folder: Path | None, now: datetime | None = None
) -> str:
    """마감 임박 + 미제출 과제의 제출 준비 안내. 제출 자체는 하지 않는다."""
    now = now or datetime.now(timezone.utc)
    left = assignment.due_at - now if assignment.due_at else None
    hours = f"{left.total_seconds() / 3600:.1f}시간" if left else "?"
    lines = [f"⏳ **제출 준비** · {course.display_name} · {assignment.name}",
             f"    마감까지 {hours} · {_when(assignment.due_at)}"]
    if assignment.allowed_extensions:
        lines.append(f"    허용 형식 {', '.join(assignment.allowed_extensions)}")
    if folder is not None and folder.exists():
        files = sorted(p.name for p in folder.glob("*") if p.is_file())
        if files:
            lines.append(f"    폴더 {folder}")
            lines.append("    파일 " + ", ".join(files[:8]))
    if assignment.html_url:
        submit_url = f"{assignment.html_url}/submissions/new" if assignment.is_online_upload else assignment.html_url
        lines.append(f"    [제출 페이지 열기]({submit_url})")
    lines.append("    ※ 제출은 직접 눌러주세요 (자동 제출 안 함)")
    return "\n".join(lines)


def pick_new(assignments: list[Assignment], seen: set[str]) -> list[Assignment]:
    """이전에 브리핑한 적 없는 과제만. key 는 `course_id:assignment_id`."""
    return [a for a in assignments if f"{a.course_id}:{a.id}" not in seen]


def pick_due_soon(
    assignments: list[Assignment], now: datetime, window: timedelta = DUE_SOON
) -> list[Assignment]:
    out = []
    for a in assignments:
        if a.submitted or a.due_at is None:
            continue
        if timedelta(0) < a.due_at - now <= window:
            out.append(a)
    out.sort(key=lambda a: a.due_at)  # type: ignore[arg-type,return-value]
    return out


def attachment_names(attachments: tuple[Attachment, ...]) -> str:
    return ", ".join(a.filename for a in attachments) or "-"
