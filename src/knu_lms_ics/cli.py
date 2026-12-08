import argparse
import logging
from dataclasses import replace
import os
import sys
import time
from pathlib import Path

from .report import print_report
from .run import run_once
from .settings import (
    EFFORT_LEVELS, EFFORT_NONE, ConfigError, load_config, load_dotenv, load_settings,
)

QUIET_LOGGERS = ("httpx", "httpx2", "httpcore", "anthropic")

log = logging.getLogger("knu_lms_ics")


def print_providers() -> int:
    """어떤 LLM 백엔드를 지금 쓸 수 있는지 보여준다(키 값은 절대 출력하지 않는다)."""
    from .llm import CLI_COMMANDS, PRESETS, available_providers

    names = available_providers()
    print(f"사용 가능: {', '.join(names) if names else '(없음)'}\n")
    for name, (base_url, key_env, default_model) in PRESETS.items():
        mark = "✓" if name in names else " "
        url = base_url or "(CUSTOM_LLM_BASE_URL)"
        print(f" [{mark}] {name:<12} {key_env:<22} 기본모델={default_model or '-':<34} {url if name != 'anthropic' else ''}")
    for name, (command, _) in CLI_COMMANDS.items():
        mark = "✓" if name in names else " "
        print(f" [{mark}] {name:<12} {' '.join(command):<48} (CLI, API 키 불필요)")
    print(f"\n현재 선택: LLM_PROVIDER = {os.environ.get('LLM_PROVIDER') or 'anthropic'}")
    return 0


def _organize_assignments(settings, args) -> int:
    """과제를 `--out/<과목>/<과제>/` 로 정리한다. 첨부 원본 + 추출 텍스트 + README.md."""
    import json

    from .assignments import organize
    from .collect import fetch_courses
    from .canvas import CanvasClient, CanvasError

    app = load_config(Path("config/config.yaml"))
    with CanvasClient(settings.canvas_base_url, settings.canvas_token) as client:
        courses, _ = fetch_courses(client, app)
        result = organize(
            client, settings.canvas_base_url, courses, Path(args.out),
            only_unsubmitted=not args.all, force=args.force,
        )
    for a in result.assignments:
        due = a.due_at.strftime("%m/%d %H:%M") if a.due_at else "-"
        print(f"  {due}  {a.name}")
    print(json.dumps({
        "assignments": len(result.assignments),
        "downloaded": result.downloaded,
        "existing": result.skipped_existing,
        "failed": result.failed,
    }, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["providers"]:
        load_dotenv(Path(".env"))
        return print_providers()
    parser = argparse.ArgumentParser(prog="knu-lms-ics", description="KNU LMS 일정을 ICS 피드로 만든다")
    parser.add_argument("--once", action="store_true", help="한 번만 실행하고 끝냄")
    parser.add_argument("--dry-run", action="store_true", help="피드·캐시를 쓰지 않고 수집·추출 결과만 출력")
    parser.add_argument("--model", help="시험 추출 모델 (기본: LLM_MODEL, 구 EXAM_MODEL)")
    parser.add_argument("--provider", help="LLM 백엔드 (기본: LLM_PROVIDER). `providers` 로 목록 확인")
    parser.add_argument("--effort", choices=[*EFFORT_LEVELS, EFFORT_NONE], help="effort (none이면 보내지 않음)")
    parser.add_argument("--env-file", default=".env", help="환경변수 파일 (이미 설정된 값이 우선)")
    parser.add_argument("--assignments", action="store_true",
                        help="피드 대신 과제를 내려받아 과제별 폴더로 정리한다")
    parser.add_argument("--out", default="assignments", help="과제 정리 위치 (--assignments 와 함께)")
    parser.add_argument("--all", action="store_true", help="제출 완료한 과제도 포함 (--assignments 와 함께)")
    parser.add_argument("--force", action="store_true", help="기존 첨부도 다시 내려받음")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)

    load_dotenv(Path(args.env_file))
    try:
        settings = load_settings(require_feed=not args.dry_run)
    except ConfigError as e:
        log.error("설정 오류: %s", e)
        return 2
    if args.provider:
        settings = replace(settings, llm_provider=args.provider)
    model = args.model or settings.exam_model
    effort = settings.exam_effort if args.effort is None else (None if args.effort == EFFORT_NONE else args.effort)

    if args.assignments:
        return _organize_assignments(settings, args)

    if args.dry_run:
        result = run_once(settings, dry_run=True, model=model, effort=effort)
        print_report(result)
        return 0 if result.ok else 1
    if args.once:
        return 0 if run_once(settings, dry_run=False, model=model, effort=effort).ok else 1

    interval = settings.interval_minutes * 60
    log.info("워커 시작: %d분 간격", settings.interval_minutes)
    while True:
        started = time.monotonic()
        run_once(settings, dry_run=False, model=model, effort=effort)
        time.sleep(max(0.0, interval - (time.monotonic() - started)))
