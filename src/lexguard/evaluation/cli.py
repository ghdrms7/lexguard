"""`lexguard eval ...` 명령. 실행 폴더는 eval/runs/{날짜}/ 가 기본이다."""

import json
import sys
from datetime import date, datetime
from pathlib import Path

import typer

from lexguard.config import DEFAULT_DATASET, DEFAULT_DB, EVAL_DIR, load_aliases
from lexguard.evaluation import runner
from lexguard.evaluation.dataset import DatasetError, check_dataset, load_dataset, select
from lexguard.evaluation.report import build_report
from lexguard.evaluation.runs import MODES, load_records, record_from_manual, save_record
from lexguard.evaluation.score import Scorer, aggregate, by_category
from lexguard.evaluation.sheet import approve, build_sheet
from lexguard.store import Store

eval_app = typer.Typer(help="평가셋 검증·실행·채점 (F9)", no_args_is_help=True)
MANIFEST = "manifest.json"


def _default_run_dir() -> Path:
    return EVAL_DIR / "runs" / date.today().isoformat()


def _load(dataset: Path):
    try:
        return load_dataset(dataset)
    except (DatasetError, OSError) as e:
        typer.echo(f"평가셋을 읽을 수 없습니다: {e}", err=True)
        raise typer.Exit(1) from e


def _manifest(run_dir: Path) -> dict:
    path = run_dir / MANIFEST
    if not path.exists():
        typer.echo(f"{path}가 없습니다. 먼저 `lexguard eval prepare`를 실행하세요.", err=True)
        raise typer.Exit(1)
    return json.loads(path.read_text(encoding="utf-8"))


def _questions_of(manifest: dict):
    questions = _load(Path(manifest["dataset"]))
    wanted = set(manifest["ids"])
    return [q for q in questions if q.id in wanted]


def _check_mode(mode: str) -> str:
    if mode not in MODES:
        raise typer.BadParameter(f"mode는 {'/'.join(MODES)} 중 하나여야 합니다")
    return mode


@eval_app.command("check")
def check(
    dataset: Path = typer.Option(DEFAULT_DATASET, help="평가셋 JSONL"),
    db: Path = typer.Option(DEFAULT_DB, help="SQLite DB 경로"),
) -> None:
    """평가셋 형식과 정답 키·문구를 저장된 원문과 대조한다."""
    questions = _load(dataset)
    store = Store(db)
    try:
        problems = check_dataset(questions, store)
    finally:
        store.close()
    reviewed = sum(q.reviewed for q in questions)
    out = sum(q.scope == "out" for q in questions)
    typer.echo(f"문항 {len(questions)}개 (범위 밖 {out}개), 검토 완료 {reviewed}개")
    for p in problems:
        typer.echo(f"[문제] {p}")
    if problems:
        raise typer.Exit(1)
    typer.echo("[통과]")


@eval_app.command("sheet")
def sheet(
    dataset: Path = typer.Option(DEFAULT_DATASET, help="평가셋 JSONL"),
    db: Path = typer.Option(DEFAULT_DB, help="SQLite DB 경로"),
    out: Path = typer.Option(EVAL_DIR / "review_sheet.md", help="검토 시트 경로"),
) -> None:
    """문항·정답 후보·DB 원문을 한곳에 모은 검토 시트(마크다운)를 만든다."""
    questions = _load(dataset)
    store = Store(db)
    try:
        text = build_sheet(questions, store, load_aliases(), date.today().isoformat())
    finally:
        store.close()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    typer.echo(f"[검토 시트] {len(questions)}문항 → {out}")


@eval_app.command("approve")
def approve_questions(
    ids: list[str] = typer.Argument(..., help="검토를 마친 문항 id (예: Q001 Q002)"),
    dataset: Path = typer.Option(DEFAULT_DATASET, help="평가셋 JSONL"),
) -> None:
    """원문과 대조한 문항의 reviewed를 true로 표시한다. 다른 줄과 주석은 건드리지 않는다."""
    changed, missing = approve(dataset, set(ids))
    typer.echo(f"[확정] {len(changed)}개: {', '.join(changed) or '-'}")
    if missing:
        typer.echo(f"없는 id: {', '.join(missing)}", err=True)
        raise typer.Exit(1)


@eval_app.command("prepare")
def prepare(
    dataset: Path = typer.Option(DEFAULT_DATASET, help="평가셋 JSONL"),
    run_dir: Path = typer.Option(None, help="실행 폴더 (기본: eval/runs/오늘날짜)"),
    include_unreviewed: bool = typer.Option(
        False, "--include-unreviewed", help="검토 전 문항도 포함 (시험 실행용, 정식 결과 아님)"
    ),
) -> None:
    """실행 폴더와 문항별 질문 파일을 만든다. 수동 모드에서는 이 질문을 Desktop에 붙여 넣는다."""
    run_dir = run_dir or _default_run_dir()
    questions = select(_load(dataset), reviewed_only=not include_unreviewed)
    if not questions:
        typer.echo("대상 문항이 없습니다. reviewed가 true인 문항이 필요합니다.", err=True)
        raise typer.Exit(1)
    (run_dir / "questions").mkdir(parents=True, exist_ok=True)
    for q in questions:
        (run_dir / "questions" / f"{q.id}.txt").write_text(q.question + "\n", encoding="utf-8")
    manifest = {
        "date": date.today().isoformat(),
        "dataset": str(dataset),
        "reviewed_only": not include_unreviewed,
        "ids": [q.id for q in questions],
    }
    (run_dir / MANIFEST).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    typer.echo(f"[준비] {len(questions)}문항 → {run_dir}")


@eval_app.command("run")
def run(
    mode: str = typer.Option(..., help="system(MCP 연결) | baseline(도구 없음)"),
    run_dir: Path = typer.Option(None, help="실행 폴더 (기본: eval/runs/오늘날짜)"),
    batch: int = typer.Option(10, help="이번에 실행할 최대 문항 수 (0이면 전부)"),
    delay: float = typer.Option(5.0, help="문항 사이 대기 초"),
    model: str = typer.Option(None, help="claude --model 값 (기본: 계정 기본 모델)"),
) -> None:
    """`claude -p`로 문항을 실행해 저장한다. 구독 사용량을 쓴다. 응답이 있는 문항은 건너뛴다."""
    mode = _check_mode(mode)
    run_dir = run_dir or _default_run_dir()
    questions = _questions_of(_manifest(run_dir))
    result = runner.run_batch(
        questions,
        run_dir,
        mode,
        batch=batch or None,
        delay=delay,
        model=model,
        version=runner.claude_version(),
    )
    typer.echo(
        f"[{mode}] 완료 {len(result.done)}, 기존 응답 {len(result.skipped)}, "
        f"오류 {len(result.errors)}, 남은 문항 {result.remaining}"
    )
    for e in result.errors:
        typer.echo(f"  - {e}", err=True)
    if result.rate_limited:
        typer.echo("사용량 한도에 닿아 멈췄습니다. 한도가 풀린 뒤 같은 명령으로 이어서 실행하세요.")
        raise typer.Exit(2)
    if result.remaining:
        typer.echo("같은 명령을 다시 실행하면 남은 문항을 이어서 실행합니다.")


@eval_app.command("import")
def import_response(
    qid: str = typer.Argument(..., help="문항 id (예: Q001)"),
    mode: str = typer.Option(..., help="system | baseline"),
    file: Path = typer.Option(None, "--file", help="응답 텍스트 파일 (없으면 표준입력)"),
    run_dir: Path = typer.Option(None, help="실행 폴더 (기본: eval/runs/오늘날짜)"),
) -> None:
    """수동 모드: Claude Desktop 등에서 받은 응답(전체 또는 답변 JSON)을 저장한다."""
    mode = _check_mode(mode)
    run_dir = run_dir or _default_run_dir()
    by_id = {q.id: q for q in _questions_of(_manifest(run_dir))}
    if qid not in by_id:
        typer.echo(f"{qid}는 이 실행의 대상 문항이 아닙니다.", err=True)
        raise typer.Exit(1)
    text = file.read_text(encoding="utf-8") if file else sys.stdin.read()
    if not text.strip():
        typer.echo("응답이 비어 있습니다.", err=True)
        raise typer.Exit(1)
    now = datetime.now().isoformat(timespec="seconds")
    record = record_from_manual(qid, mode, by_id[qid].question, text, now)
    record.prompt_version = runner.prompt_version(mode)
    typer.echo(f"[저장] {save_record(run_dir, record)}")


@eval_app.command("score")
def score(
    run_dir: Path = typer.Argument(..., help="실행 폴더 (eval/runs/날짜)"),
    db: Path = typer.Option(DEFAULT_DB, help="SQLite DB 경로"),
    out: Path = typer.Option(None, help="리포트 경로 (기본: eval/results/{폴더명}.md)"),
) -> None:
    """저장된 응답을 채점해 지표 비교표와 오답 사례 리포트를 만든다."""
    manifest = _manifest(run_dir)
    questions = _questions_of(manifest)
    records = {m: load_records(run_dir, m) for m in MODES}
    modes = [m for m in MODES if records[m]]
    if not modes:
        typer.echo(
            "채점할 응답이 없습니다. `lexguard eval run` 또는 `import`를 먼저 실행하세요.", err=True
        )
        raise typer.Exit(1)

    store = Store(db)
    try:
        scorer = Scorer(store, load_aliases())
        scores = {m: [scorer.score(q, records[m].get(q.id)) for q in questions] for m in modes}
        versions = store.active_versions(None)
    finally:
        store.close()

    all_records = [r for m in modes for r in records[m].values()]
    meta = {
        "dataset": f"{Path(manifest['dataset']).name} ({len(questions)}문항)",
        "reviewed_only": "예"
        if manifest["reviewed_only"]
        else "아니오 (시험 실행, 정식 결과 아님)",
        "law_db": ", ".join(f"{c} {d}" for c, d in sorted(versions.items())),
        "model": ", ".join(sorted({r.model for r in all_records if r.model})),
        "claude_version": ", ".join(
            sorted({r.claude_version for r in all_records if r.claude_version})
        ),
        "prompt_versions": ", ".join(sorted({f"{r.mode}={r.prompt_version}" for r in all_records})),
        "run_dir": str(run_dir),
    }
    metrics = {m: aggregate(scores[m]) for m in modes}
    report = build_report(
        as_of=manifest["date"],
        meta=meta,
        metrics=metrics,
        categories={m: by_category(scores[m]) for m in modes},
        scores=scores,
    )
    out = out or EVAL_DIR / "results" / f"{run_dir.name}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report, encoding="utf-8")
    out.with_suffix(".json").write_text(
        json.dumps(
            {
                "meta": meta,
                "metrics": metrics,
                "scores": {m: [s.to_dict() for s in scores[m]] for m in modes},
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    typer.echo(f"[채점] {', '.join(modes)} → {out}")
