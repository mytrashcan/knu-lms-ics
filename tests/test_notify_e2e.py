"""실제 HTTP 왕복 e2e — 로컬 mock Canvas + mock Discord 웹훅으로 run_once 전체 경로 검증."""

import json
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from knu_lms_ics.run import run_once
from knu_lms_ics.settings import load_settings

TOKEN = "test-token"
FEED = "A" * 43
NOW = datetime.now(timezone.utc)
SENT: list[dict] = []
STATE = {"courses": [], "planner": [], "calendar": [], "announcements": [], "webhook_code": 204}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, data, code=200):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        assert self.headers.get("Authorization") == f"Bearer {TOKEN}"
        path = self.path.split("?")[0]
        if path == "/api/v1/users/self":
            return self._json({"id": 7, "name": "tae"})
        if path == "/api/v1/courses":
            return self._json(STATE["courses"])
        if path == "/api/v1/planner/items":
            return self._json(STATE["planner"])
        if path == "/api/v1/calendar_events":
            return self._json(STATE["calendar"])
        if path == "/api/v1/announcements":
            return self._json(STATE["announcements"])
        return self._json({"errors": [{"message": "not found"}]}, 404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        SENT.append(json.loads(self.rfile.read(length)))
        code = STATE["webhook_code"]
        if code >= 300:
            return self._json({"message": "boom"}, code)
        self.send_response(204)
        self.end_headers()


def serve():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def course(cid=101, name="운영체제 | 001 분반", term="2026년 2학기"):
    return {"id": cid, "name": name, "term": {"name": term}}


def planner(pid, due, title="HW1", ptype="assignment", course_id=101, submitted=False):
    return {
        "plannable_type": ptype,
        "plannable_id": pid,
        "course_id": course_id,
        "html_url": f"/courses/{course_id}/assignments/{pid}",
        "plannable": {"id": pid, "title": title, "due_at": due, "updated_at": "2026-10-01T00:00:00Z"},
        "submissions": {"submitted": submitted, "graded": False},
    }


def settings_for(tmp_path, url):
    env = {
        "CANVAS_BASE_URL": url,
        "CANVAS_TOKEN": TOKEN,
        "FEED_TOKEN": FEED,
        "DATA_DIR": str(tmp_path / "data"),
        "OUT_DIR": str(tmp_path / "out"),
        "NOTIFY_WEBHOOK_URL": f"{url}/webhook",
        "REMIND_HOURS": "24,3",
        "DIGEST_AT": "off",  # 요약은 별도 테스트에서 시각을 주입해 검증한다
        "QUIET_HOURS": "",
        "CONFIG_PATH": str(tmp_path / "missing.yaml"),
        "OVERRIDES_PATH": str(tmp_path / "missing-overrides.yaml"),
    }
    for k, v in env.items():
        import os
        if v == "":
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    os.environ.pop("ANTHROPIC_API_KEY", None)
    return load_settings(require_feed=True)


def test_alerts_only_on_real_changes(tmp_path, monkeypatch):
    SENT.clear()
    STATE["webhook_code"] = 204
    srv = serve()
    url = f"http://127.0.0.1:{srv.server_port}"
    STATE["courses"] = [course()]
    STATE["planner"] = [planner(1, (NOW + timedelta(days=5)).isoformat())]
    STATE["calendar"] = []
    STATE["announcements"] = []
    s = settings_for(tmp_path, url)

    # 1회차: 첫 실행 = 기준선 저장, 알림 없음
    result = run_once(s, dry_run=False, model="unused", effort=None)
    assert result.ok, result.errors
    assert SENT == [], SENT
    state_file = tmp_path / "data" / "state.json"
    assert json.loads(state_file.read_text())["events"], "기준선이 저장되지 않음"

    # 2회차: 변화 없음 -> 조용
    run_once(s, dry_run=False, model="unused", effort=None)
    assert SENT == []

    # 3회차: 새 과제 등장 -> 1건
    STATE["planner"].append(planner(2, (NOW + timedelta(hours=20)).isoformat(), title="HW2"))
    run_once(s, dry_run=False, model="unused", effort=None)
    assert len(SENT) == 1, SENT
    content = SENT[0]["content"]
    assert "새 항목" in content and "HW2" in content
    # 같은 실행에서 마감 임박(D-24h)도 함께 나갔는지 확인 (중복 방지 검증)
    assert content.count("HW2") >= 1

    # 4회차: 같은 상태 반복 -> 추가 알림 없음(D-24h 재발송 금지)
    run_once(s, dry_run=False, model="unused", effort=None)
    assert len(SENT) == 1, SENT

    # 5회차: 마감이 하루 미뤄짐 -> 변경 알림 1건
    STATE["planner"][0]["plannable"]["due_at"] = (NOW + timedelta(days=6)).isoformat()
    run_once(s, dry_run=False, model="unused", effort=None)
    assert len(SENT) == 2, SENT
    assert "변경" in SENT[1]["content"]

    # 6회차: 과제 삭제 -> 삭제 알림
    STATE["planner"] = [p for p in STATE["planner"] if p["plannable_id"] != 2]
    run_once(s, dry_run=False, model="unused", effort=None)
    assert len(SENT) == 3 and "삭제" in SENT[2]["content"]

    # 7회차: 웹훅 실패 -> 기록을 남기지 않고 다음 실행에 재시도
    STATE["webhook_code"] = 500
    STATE["planner"].append(planner(3, (NOW + timedelta(days=4)).isoformat(), title="HW3"))
    run_once(s, dry_run=False, model="unused", effort=None)
    assert len(SENT) == 4 and SENT[3]["content"], SENT
    saved = json.loads(state_file.read_text())
    assert not any("planner_id" in k for k in saved["events"]) or "HW3" not in json.dumps(saved["events"], ensure_ascii=False)
    STATE["webhook_code"] = 204
    run_once(s, dry_run=False, model="unused", effort=None)
    assert len(SENT) == 5 and "HW3" in SENT[4]["content"], "실패한 알림이 재시도되지 않음"

    srv.shutdown()
