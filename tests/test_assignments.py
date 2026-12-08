import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from knu_lms_ics.assignments import (
    fetch_assignments, organize, parse_assignment, safe_name, download_attachment,
)
from knu_lms_ics.canvas import CanvasClient, CanvasError
from knu_lms_ics.models import Course

DUE = "2026-10-28T14:59:00Z"
RAW = {
    "id": 11, "name": "AVL 트리 구현", "html_url": "/courses/101/assignments/11",
    "description": "<p>AVL 트리를 직접 구현하고 테스트를 통과시키세요.</p>",
    "due_at": DUE, "points_possible": 100.0,
    "submission_types": ["online_upload"], "allowed_extensions": ["py", "zip"],
    "has_submitted_submissions": False, "updated_at": "2026-10-01T00:00:00Z",
    "attachments": [{"id": 5, "filename": "spec.pdf", "url": "https://files/x/spec.pdf", "size": 1024}],
}
OS = Course(101, "운영체제 | 001 분반", "운영체제", "2026년 2학기")


def test_parse_assignment_maps_all_fields():
    a = parse_assignment(RAW, OS.id)
    assert a is not None
    assert a.name == "AVL 트리 구현" and a.points_possible == 100.0
    assert a.due_at == datetime(2026, 10, 28, 14, 59, tzinfo=timezone.utc)
    assert a.allowed_extensions == ("py", "zip")
    assert a.is_online_upload and not a.submitted
    assert a.attachments[0].filename == "spec.pdf" and a.attachments[0].suffix == ".pdf"


def test_parse_assignment_rejects_garbage():
    assert parse_assignment({"name": "x"}, 1) is None
    assert parse_assignment({"id": 1}, 1) is None


def test_safe_name_strips_path_and_caps_length():
    # 경로 구분자는 밑줄로, 앞뒤 점은 제거된다(디렉터리 탈출 방지)
    assert safe_name("../../etc/passwd") == "_.._etc_passwd"
    assert "/" not in safe_name("a/b/c")
    assert safe_name("a:b*c?d") == "a_b_c_d"
    long = "가" * 200
    assert len(safe_name(long)) <= 80
    assert safe_name("   ") == "untitled"


def course_client(monkeypatch, courses, payload):
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/courses":
            return httpx.Response(200, json=courses)
        if path.endswith("/assignments"):
            cid = int(path.split("/")[4])
            return httpx.Response(200, json=payload.get(cid, []))
        return httpx.Response(404, json={})

    client = CanvasClient("https://x", "t", transport=httpx.MockTransport(handler), sleep=lambda s: None)
    return client


def test_fetch_assignments_skips_forbidden_courses(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        cid = int(request.url.path.split("/")[4])
        if cid == 101:
            return httpx.Response(200, json=[RAW])
        return httpx.Response(403, json={"errors": []})

    client = CanvasClient("https://x", "t", transport=httpx.MockTransport(handler), sleep=lambda s: None)
    other = Course(202, "권한없음", "권한없음", "2026년 2학기")
    rows = fetch_assignments(client, [OS, other])
    assert [a.id for a in rows] == [11]


def test_organize_writes_readme_attachments_and_text(tmp_path):
    payload = b"def test():\n    assert True\n"

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/courses":
            return httpx.Response(200, json=[{"id": 101, "name": OS.name, "term": {"name": "2026년 2학기"}}])
        if path.endswith("/assignments"):
            return httpx.Response(200, json=[RAW | {"attachments": [
                {"id": 5, "filename": "starter.py", "url": "https://files/x/starter.py"}]}])
        if path.endswith("/starter.py"):
            return httpx.Response(200, content=payload, headers={"content-type": "text/x-python"})
        return httpx.Response(404, json={})

    client = CanvasClient("https://x", "t", transport=httpx.MockTransport(handler), sleep=lambda s: None)
    result = organize(client, "https://x", [OS], tmp_path, only_unsubmitted=True)
    assert len(result.assignments) == 1 and result.downloaded == 1
    folder = tmp_path / "운영체제" / "AVL 트리 구현"
    readme = (folder / "README.md").read_text(encoding="utf-8")
    assert "# AVL 트리 구현" in readme and "starter.py" in readme and "파일 업로드" in readme
    assert (folder / "attachments" / "starter.py").read_bytes() == payload
    assert "def test()" in (folder / "text" / "starter.txt").read_text(encoding="utf-8")


def test_organize_skips_submitted_and_existing(tmp_path):
    inner = RAW | {"has_submitted_submissions": True, "attachments": []}
    live = RAW | {"id": 12, "name": "두번째", "attachments": []}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/courses":
            return httpx.Response(200, json=[{"id": 101, "name": OS.name, "term": {"name": "2026년 2학기"}}])
        return httpx.Response(200, json=[inner, live])

    client = CanvasClient("https://x", "t", transport=httpx.MockTransport(handler), sleep=lambda s: None)
    result = organize(client, "https://x", [OS], tmp_path)
    assert [a.id for a in result.assignments] == [12]

    result2 = organize(client, "https://x", [OS], tmp_path)
    assert (tmp_path / "운영체제" / "두번째" / "README.md").exists()


def test_download_attachment_reports_failure(monkeypatch, tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={})

    client = CanvasClient("https://x", "t", transport=httpx.MockTransport(handler), sleep=lambda s: None)
    att = parse_assignment(RAW, 101).attachments[0]
    path, status = download_attachment(client, "https://x", att, tmp_path)
    assert path is None and status == "failed"


def test_download_attachment_enforces_size_limit(tmp_path):
    from knu_lms_ics.assignments import MAX_ATTACHMENT_BYTES
    big = b"x" * (MAX_ATTACHMENT_BYTES + 10)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=big)

    client = CanvasClient("https://x", "t", transport=httpx.MockTransport(handler), sleep=lambda s: None)
    att = parse_assignment(RAW, 101).attachments[0]
    path, status = download_attachment(client, "https://x", att, tmp_path, force=True)
    assert path is None and status == "failed"
    assert not any(tmp_path.iterdir()), "크기 초과 파일이 남음"
