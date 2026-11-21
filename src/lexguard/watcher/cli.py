"""`lexguard watch` 명령 (F7). 스케줄링은 OS 스케줄러(cron, 작업 스케줄러)에 맡긴다."""

import json
from pathlib import Path

import typer

from lexguard.collector.client import CollectorError, LawApiClient
from lexguard.collector.history import DEFAULT_KEEP, refresh_law
from lexguard.config import (
    DEFAULT_DB,
    DEFAULT_RAW_DIR,
    DEFAULT_REQ_DIR,
    REPORTS_DIR,
    get_law_oc,
    load_aliases,
    load_laws,
)
from lexguard.store import Store
from lexguard.watcher.service import AmendmentService


def watch(
    since: str = typer.Option(
        None, help="이 날짜(YYYY-MM-DD) 이후 시행되는 개정만 (기본: 30일 전)"
    ),
    guideline: Path = typer.Option(None, help="사내 지침(.md/.txt): 영향 요건의 후보 조항도 표시"),
    refresh: bool = typer.Option(
        True, "--refresh/--no-refresh", help="법제처에서 새 버전을 먼저 확인·수집 (LAW_OC 필요)"
    ),
    phase: int = typer.Option(None, help="특정 Phase만 확인 (기본: laws.yaml의 전체 법령)"),
    keep: int = typer.Option(DEFAULT_KEEP, help="새로 수집할 때 현행 포함 보관 버전 수"),
    db: Path = typer.Option(DEFAULT_DB, help="SQLite DB 경로"),
    raw_dir: Path = typer.Option(DEFAULT_RAW_DIR, help="원본 응답 저장 경로"),
    req_dir: Path = typer.Option(DEFAULT_REQ_DIR, "--req-dir", help="요건 YAML 폴더"),
    out_dir: Path = typer.Option(REPORTS_DIR, help="리포트 저장 폴더"),
    as_json: bool = typer.Option(False, "--json", help="리포트 대신 JSON 출력"),
) -> None:
    """새 개정을 확인하고 영향받는 요건을 reports/amendment_{날짜}.md로 만든다."""
    store = Store(db)
    try:
        failed = 0
        if refresh:
            client = LawApiClient(get_law_oc())
            try:
                for spec in (s for s in load_laws() if phase is None or s.phase == phase):
                    try:
                        r = refresh_law(spec, client, store, raw_dir, keep)
                    except CollectorError as e:
                        failed += 1
                        typer.echo(f"[실패] {spec.name}: {e}", err=True)
                        continue
                    if r.changed:
                        typer.echo(
                            f"[새 버전] {spec.name}: {', '.join(r.new_dates) or '현행 전환'}"
                        )
                    else:
                        typer.echo(f"[변동 없음] {spec.name}")
            finally:
                client.close()
        service = AmendmentService(store, load_aliases(), req_dir, out_dir)
        result = service.watch_amendments(
            since, str(guideline) if guideline else None, save=not as_json
        )
    finally:
        store.close()
    if result["status"] != "ok":
        typer.echo(f"[오류] {result['message']}", err=True)
        raise typer.Exit(1)
    if as_json:
        typer.echo(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        n = len(result["transitions"])
        typer.echo(f"[개정 리포트] 변경 {n}건 → {result['report_path']}")
    if failed:
        raise typer.Exit(1)
