"""조용 시간 / 아침 요약을 고정 시각으로 e2e 검증."""

import json
import os
from datetime import datetime, timedelta, timezone

import pytest

import tests.test_notify_e2e as h
from knu_lms_ics.run import run_once
from knu_lms_ics.settings import load_settings

# KST 2026-10-05 08:05 / 23:05
MORNING = datetime(2026, 10, 4, 23, 5, tzinfo=timezone.utc)
NIGHT = MORNING + timedelta(hours=15)


@pytest.fixture()
def hub(tmp_path):
    """mock Canvas + mock 웹훅. 상태(플래너)는 테스트가 채운다."""
    h.SENT.clear()
    h.STATE["webhook_code"] = 204
    h.STATE["courses"] = [h.course()]
    h.STATE["calendar"] = []
    h.STATE["announcements"] = []
    h.STATE["planner"] = [h.planner(1, (MORNING + timedelta(days=2)).isoformat(), title="이틀 뒤 과제")]
    srv = h.serve()
    h.NOW = MORNING
    settings = h.settings_for(tmp_path, f"http://127.0.0.1:{srv.server_port}")
    yield srv, settings, tmp_path
    srv.shutdown()
    for key in ("DIGEST_AT", "QUIET_HOURS"):
        os.environ.pop(key, None)


def reload(**env):
    for k, v in env.items():
        os.environ[k] = v
    return load_settings(require_feed=True)


def test_digest_sent_once_per_day(hub):
    _, _, tmp = hub
    s = reload(DIGEST_AT="08:00")

    res = run_once(s, dry_run=False, model="u", effort=None, now=MORNING)
    assert res.ok, res.errors
    assert res.digest and "이틀 뒤 과제" in res.digest
    assert h.SENT and h.SENT[0]["content"].startswith("**KNU LMS 아침 요약**")

    # 같은 날 두 번째 실행: 요약 재발송 없음
    run_once(s, dry_run=False, model="u", effort=None, now=MORNING + timedelta(minutes=30))
    digests = [m for m in h.SENT if m["content"].startswith("**KNU LMS 아침 요약**")]
    assert len(digests) == 1, "같은 날 요약이 두 번 나감"

    # 다음 날 같은 시각: 요약은 다시 1건
    run_once(s, dry_run=False, model="u", effort=None, now=MORNING + timedelta(days=1))
    digests = [m for m in h.SENT if m["content"].startswith("**KNU LMS 아침 요약**")]
    assert len(digests) == 2


def test_digest_failure_retries_next_run(hub):
    _, _, tmp = hub
    s = reload(DIGEST_AT="08:00")
    h.STATE["webhook_code"] = 500
    run_once(s, dry_run=False, model="u", effort=None, now=MORNING)
    saved = json.loads((tmp / "data" / "state.json").read_text())
    assert "digest_last_sent" not in saved, "실패했는데 보냈다고 기록함"

    h.STATE["webhook_code"] = 204
    run_once(s, dry_run=False, model="u", effort=None, now=MORNING + timedelta(minutes=10))
    assert any(m["content"].startswith("**KNU LMS 아침 요약**") for m in h.SENT)


def test_quiet_hours_hold_reminders_only(hub):
    _, _, _ = hub
    s = reload(DIGEST_AT="off", QUIET_HOURS="22-8")
    # 20시간 뒤 마감 — 조용 시간(23:05)에 D-24h 구간에 들어간다
    due = NIGHT + timedelta(hours=20)
    h.STATE["planner"] = [h.planner(5, due.isoformat(), title="임박 과제")]
    run_once(s, dry_run=False, model="u", effort=None, now=MORNING)  # 기준선
    assert h.SENT == []

    res = run_once(s, dry_run=False, model="u", effort=None, now=NIGHT)  # KST 23:05
    assert res.due_soon == [], res.due_soon
    assert all("D-24h" not in m for m in res.messages), "조용 시간에 임박 알림이 나감"

    # 조용 시간 종료 후 같은 임박 알림이 나가야 한다(보류했을 뿐 소실 아님)
    res2 = run_once(s, dry_run=False, model="u", effort=None, now=NIGHT + timedelta(hours=9))
    assert any("D-24h" in m for m in res2.messages), (res2.messages, h.SENT)


def test_changes_still_alerted_during_quiet_hours(hub):
    _, _, _ = hub
    s = reload(DIGEST_AT="off", QUIET_HOURS="22-8")
    run_once(s, dry_run=False, model="u", effort=None, now=MORNING)

    h.STATE["planner"].append(h.planner(9, (MORNING + timedelta(days=3)).isoformat(), title="밤에 뜬 새 과제"))
    res = run_once(s, dry_run=False, model="u", effort=None, now=NIGHT)
    assert any("새 항목" in m for m in res.messages), res.messages
    assert any("밤에 뜬 새 과제" in m["content"] for m in h.SENT)
