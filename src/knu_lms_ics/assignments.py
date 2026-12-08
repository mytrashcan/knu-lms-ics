"""과제 수집 + 첨부 다운로드 + 과제별 폴더 정리.

플래너(`/planner/items`)는 마감만 준다. 실제 과제 내용(설명 HTML, 첨부 파일,
제출 방식, 허용 확장자)은 `/courses/{id}/assignments` 에서만 나온다.
첨부 URL은 만료되는 signed URL 이므로 **수집한 그 실행에서 바로 내려받아야** 한다.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from .canvas import CanvasClient, CanvasError
from .models import Assignment, Attachment, Course, submission_label
from .textract import extract_text

log = logging.getLogger(__name__)

PER_PAGE = 100
MAX_ATTACHMENT_BYTES = 50 * 1024 * 1024
UNSAFE_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
MAX_NAME_CHARS = 80
DOWNLOAD_TIMEOUT_SEC = 120


@dataclass
class Organized:
    """정리 결과 — 알림·리포트가 쓰는 요약."""

    root: Path
    assignments: list[Assignment]
    downloaded: int = 0
    skipped_existing: int = 0
    failed: list[str] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.failed is None:
            self.failed = []


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def safe_name(text: str, fallback: str = "untitled") -> str:
    """파일 시스템에 안전한 이름. 윈도우·맥·리눅스 공통으로 금지 문자를 지운다."""
    cleaned = UNSAFE_CHARS.sub("_", (text or "").strip()).strip(" .")
    cleaned = re.sub(r"\s+", " ", cleaned)
    if len(cleaned) > MAX_NAME_CHARS:
        digest = hashlib.sha1(cleaned.encode("utf-8")).hexdigest()[:6]
        cleaned = f"{cleaned[:MAX_NAME_CHARS - 9]}~{digest}"
    return cleaned or fallback


def parse_assignment(raw: dict, course_id: int) -> Assignment | None:
    if not isinstance(raw, dict) or not raw.get("id") or not raw.get("name"):
        return None
    attachments = tuple(
        Attachment(
            id=int(a["id"]),
            filename=a.get("filename") or a.get("display_name") or f"attachment-{a['id']}",
            url=a.get("url") or a.get("html_url") or "",
            size=a.get("size"),
            content_type=a.get("content_type") or a.get("mime_class"),
        )
        for a in (raw.get("attachments") or [])
        if isinstance(a, dict) and a.get("id")
    )
    return Assignment(
        id=int(raw["id"]),
        course_id=course_id,
        name=raw["name"].strip(),
        html_url=raw.get("html_url") or "",
        description_html=raw.get("description") or "",
        due_at=parse_iso(raw.get("due_at")),
        unlock_at=parse_iso(raw.get("unlock_at")),
        points_possible=raw.get("points_possible"),
        submission_types=tuple(raw.get("submission_types") or ()),
        allowed_extensions=tuple(raw.get("allowed_extensions") or ()),
        has_submitted_submissions=bool(raw.get("has_submitted_submissions")),
        attachments=attachments,
        updated_at=raw.get("updated_at"),
    )


def fetch_assignments(client: CanvasClient, courses: list[Course]) -> list[Assignment]:
    """과목별 과제 목록. 권한이 없는 과목(403/404)은 건너뛰고 나머지는 살린다."""
    out: list[Assignment] = []
    for course in courses:
        try:
            rows = client.get_all(f"/api/v1/courses/{course.id}/assignments", [("per_page", PER_PAGE)])
        except CanvasError as e:
            if e.status in (403, 404):
                log.info("과제 조회 권한 없음 — 과목 %s 건너뜀", course.id)
                continue
            raise
        for raw in rows:
            parsed = parse_assignment(raw, course.id)
            if parsed is not None:
                out.append(parsed)
    out.sort(key=lambda a: (a.due_at or datetime.max.replace(tzinfo=timezone.utc), a.name))
    return out


def _absolute(base_url: str, url: str) -> str:
    if not url:
        return ""
    if urlsplit(url).scheme:
        return url
    return urljoin(base_url.rstrip("/") + "/", url)


def download_attachment(
    client: CanvasClient, base_url: str, att: Attachment, dest_dir: Path, *, force: bool = False
) -> tuple[Path | None, str]:
    """첨부 하나를 내려받는다. (경로, 상태) — 상태는 downloaded|exists|too_big|failed."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / safe_name(att.filename, f"attachment-{att.id}")
    if target.exists() and not force:
        return target, "exists"
    url = _absolute(base_url, att.url)
    if not url:
        return None, "failed"
    try:
        with client.download(url, timeout=DOWNLOAD_TIMEOUT_SEC, max_bytes=MAX_ATTACHMENT_BYTES) as (info, tmp):
            if info["bytes"] > MAX_ATTACHMENT_BYTES:
                return None, "too_big"
            final = dest_dir / target.name
            tmp.replace(final)
            return final, "downloaded"
    except CanvasError as e:
        log.warning("첨부 다운로드 실패 %s: %s", att.filename, e)
        return None, "failed"


def _readme(assignment: Assignment, course: Course, files: list[tuple[str, str]]) -> str:
    due = assignment.due_at.astimezone().strftime("%Y-%m-%d %H:%M") if assignment.due_at else "없음"
    lines = [
        f"# {assignment.name}",
        "",
        f"- 과목: {course.display_name} ({course.id})",
        f"- 마감: {due}{'  ✅ 제출 완료' if assignment.submitted else ''}",
        f"- 배점: {assignment.points_possible if assignment.points_possible is not None else '-'}",
        f"- 제출 방식: {submission_label(assignment.submission_types)}",
    ]
    if assignment.allowed_extensions:
        lines.append(f"- 허용 확장자: {', '.join(assignment.allowed_extensions)}")
    lines += ["", f"- LMS 원문: {assignment.html_url}", ""]
    if files:
        lines += ["## 첨부", ""]
        for name, status in files:
            lines.append(f"- `{name}` — {status}")
        lines.append("")
    return "\n".join(lines)


def organize(
    client: CanvasClient,
    base_url: str,
    courses: list[Course],
    root: Path,
    *,
    only_unsubmitted: bool = True,
    force: bool = False,
) -> Organized:
    """과제를 `root/<과목>/<과제>/` 로 정리한다. 첨부 원본 + 추출 텍스트 + README.md."""
    by_id = {c.id: c for c in courses}
    assignments = [
        a for a in fetch_assignments(client, courses)
        if by_id.get(a.course_id) and not (only_unsubmitted and a.submitted)
    ]
    result = Organized(root=root, assignments=assignments)
    for assignment in assignments:
        course = by_id[assignment.course_id]
        folder = root / safe_name(course.display_name, str(course.id)) / safe_name(assignment.name, str(assignment.id))
        files: list[tuple[str, str]] = []
        for att in assignment.attachments:
            path, status = download_attachment(client, base_url, att, folder / "attachments", force=force)
            if status == "downloaded":
                result.downloaded += 1
            elif status == "exists":
                result.skipped_existing += 1
            elif status == "failed":
                result.failed.append(att.filename)
            files.append((att.filename, status))
            if path is not None and status in ("downloaded", "exists"):
                text = extract_text(path)
                if text:
                    (folder / "text").mkdir(parents=True, exist_ok=True)
                    (folder / "text" / f"{path.stem}.txt").write_text(text, encoding="utf-8")
        (folder / "README.md").parent.mkdir(parents=True, exist_ok=True)
        (folder / "README.md").write_text(_readme(assignment, course, files), encoding="utf-8")
    log.info("과제 정리: %d건, 첨부 %d개 내려받음, 기존 %d개, 실패 %d개",
             len(assignments), result.downloaded, result.skipped_existing, len(result.failed))
    return result
