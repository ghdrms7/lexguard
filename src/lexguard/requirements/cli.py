"""`lexguard req ...` 명령 (F5 요건 DB)."""

from datetime import date
from pathlib import Path

import typer

from lexguard.config import DEFAULT_DB, DEFAULT_REQ_DIR, REPORTS_DIR
from lexguard.requirements.models import RequirementError, load_requirements
from lexguard.requirements.sheet import approve, build_sheet
from lexguard.requirements.validate import validate
from lexguard.store import Store

req_app = typer.Typer(help="요건 DB 검증·검토·확정 (F5)", no_args_is_help=True)


def _load(directory: Path):
    try:
        return load_requirements(directory)
    except (RequirementError, OSError) as e:
        typer.echo(f"요건 파일을 읽을 수 없습니다: {e}", err=True)
        raise typer.Exit(1) from e


@req_app.command("validate")
def validate_cmd(
    directory: Path = typer.Option(DEFAULT_REQ_DIR, "--dir", help="요건 YAML 폴더"),
    db: Path = typer.Option(DEFAULT_DB, help="SQLite DB 경로"),
) -> None:
    """스키마, 근거 조문 존재, 요건에 쓰인 수치의 원문 근거를 점검한다. 오류가 있으면 종료 코드 1."""
    requirements = _load(directory)
    store = Store(db)
    try:
        report = validate(requirements, store)
    finally:
        store.close()
    reviewed = len(requirements) - len(report.unreviewed)
    typer.echo(f"요건 {len(requirements)}개 (검토 완료 {reviewed}개)")
    for message in report.errors:
        typer.echo(f"[오류] {message}")
    for message in report.warnings:
        typer.echo(f"[경고] {message}")
    if report.errors:
        raise typer.Exit(1)
    typer.echo("[통과]")


@req_app.command("list")
def list_cmd(
    directory: Path = typer.Option(DEFAULT_REQ_DIR, "--dir", help="요건 YAML 폴더"),
    only_unreviewed: bool = typer.Option(False, "--unreviewed", help="미검토 요건만"),
) -> None:
    """요건 목록을 출력한다."""
    for r in _load(directory):
        if only_unreviewed and r.reviewed:
            continue
        mark = "✅" if r.reviewed else "⬜"
        typer.echo(f"{mark} {r.req_id}  [{r.category}] {r.title}  ({', '.join(r.source_keys)})")


@req_app.command("sheet")
def sheet_cmd(
    directory: Path = typer.Option(DEFAULT_REQ_DIR, "--dir", help="요건 YAML 폴더"),
    db: Path = typer.Option(DEFAULT_DB, help="SQLite DB 경로"),
    out: Path = typer.Option(REPORTS_DIR / "requirement_review.md", help="검토 시트 경로"),
) -> None:
    """요건·점검 포인트·근거 조문 원문을 한곳에 모은 검토 시트(마크다운)를 만든다."""
    requirements = _load(directory)
    store = Store(db)
    try:
        text = build_sheet(requirements, store, date.today().isoformat())
    finally:
        store.close()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    typer.echo(f"[검토 시트] 요건 {len(requirements)}개 → {out}")


@req_app.command("approve")
def approve_cmd(
    ids: list[str] = typer.Argument(..., help="검토를 마친 요건 ID (예: REQ-SAFE-008-01)"),
    directory: Path = typer.Option(DEFAULT_REQ_DIR, "--dir", help="요건 YAML 폴더"),
) -> None:
    """원문과 대조한 요건의 reviewed를 true로 표시한다. 다른 줄과 주석은 건드리지 않는다."""
    changed, missing = approve(directory, set(ids))
    typer.echo(f"[확정] {len(changed)}개: {', '.join(changed) or '-'}")
    if missing:
        typer.echo(f"없는 ID: {', '.join(missing)}", err=True)
        raise typer.Exit(1)
