"""LexGuard CLI 진입점."""

import json
from pathlib import Path

import typer

from lexguard import __version__
from lexguard.collector.client import CollectorError, LawApiClient
from lexguard.collector.collect import collect_one
from lexguard.collector.history import DEFAULT_KEEP, collect_history
from lexguard.config import (
    DEFAULT_DB,
    DEFAULT_RAW_DIR,
    DISCLAIMER,
    get_law_oc,
    load_aliases,
    load_laws,
)
from lexguard.evaluation.cli import eval_app
from lexguard.gap.cli import gap_context, gap_report
from lexguard.requirements.cli import req_app
from lexguard.retriever.query import parse_article_no
from lexguard.retriever.search import Retriever
from lexguard.store import Store
from lexguard.verifier.verify import verify_citations
from lexguard.watcher.cli import watch

app = typer.Typer(
    help="LexGuard: 보안 법령 컴플라이언스 에이전트 (검토 보조 도구)", no_args_is_help=True
)
app.add_typer(eval_app, name="eval")
app.add_typer(req_app, name="req")
app.command("gap-context")(gap_context)
app.command("gap-report")(gap_report)
app.command("watch")(watch)


@app.callback()
def main() -> None:
    """LexGuard: 보안 법령 컴플라이언스 에이전트 (검토 보조 도구)."""


@app.command()
def version() -> None:
    """버전을 출력한다."""
    typer.echo(__version__)


@app.command()
def collect(
    phase: int = typer.Option(..., help="수집할 Phase 번호 (config/laws.yaml 기준)"),
    db: Path = typer.Option(DEFAULT_DB, help="SQLite DB 경로"),
    raw_dir: Path = typer.Option(DEFAULT_RAW_DIR, help="원본 응답 저장 경로"),
    history: bool = typer.Option(
        False, "--history", help="과거·시행예정 시행일 버전도 수집 (법령만, 행정규칙은 현행만)"
    ),
    keep: int = typer.Option(DEFAULT_KEEP, help="--history 시 현행 포함 최근 버전 수"),
) -> None:
    """법제처 API에서 해당 Phase의 법령을 수집해 저장한다."""
    specs = [s for s in load_laws() if s.phase == phase]
    if not specs:
        typer.echo(f"Phase {phase}에 해당하는 법령이 laws.yaml에 없습니다.", err=True)
        raise typer.Exit(1)
    client = LawApiClient(get_law_oc())
    store = Store(db)
    failed = 0
    try:
        for spec in specs:
            try:
                if history:
                    h = collect_history(spec, client, store, raw_dir, keep)
                    if h.skipped_reason:
                        typer.echo(f"[건너뜀] {spec.name}: {h.skipped_reason}")
                        r = collect_one(spec, client, store, raw_dir)
                    else:
                        extra = f", 시행예정 {', '.join(h.upcoming)}" if h.upcoming else ""
                        typer.echo(f"[이력] {spec.name} 버전 {', '.join(h.saved)}{extra}")
                        continue
                else:
                    r = collect_one(spec, client, store, raw_dir)
            except CollectorError as e:
                failed += 1
                typer.echo(f"[실패] {spec.name}: {e}", err=True)
                continue
            typer.echo(
                f"[완료] {r.name} 시행일 {r.effective_date} — "
                f"조 {r.article_count}개, 단위 {r.unit_count}개 → {r.raw_path}"
            )
    finally:
        client.close()
        store.close()
    if failed:
        raise typer.Exit(1)


def parse_article_arg(raw: str) -> str:
    """'29', '제7조의2', '7의2', '7-2' → 조 번호 키('29', '7-2')."""
    article_no = parse_article_no(raw)
    if article_no is None:
        raise typer.BadParameter(f"조 번호를 해석할 수 없습니다: {raw!r}")
    return article_no


@app.command()
def show(
    law: str = typer.Argument(..., help='법령명 또는 약칭 (예: "개인정보 보호법")'),
    article: str = typer.Argument(..., help="조 번호 (예: 29, 7의2)"),
    paragraph: int | None = typer.Option(None, "--paragraph", "-p", help="특정 항만 출력"),
    db: Path = typer.Option(DEFAULT_DB, help="SQLite DB 경로"),
) -> None:
    """저장된 현행 조문의 원문을 출력한다."""
    name = load_aliases().get(law, law)
    article_no = parse_article_arg(article)
    store = Store(db)
    try:
        rows = store.get_article(name, article_no)
    finally:
        store.close()
    if paragraph is not None:
        wanted = [r for r in rows if r["paragraph_no"] == str(paragraph)]
        head = [r for r in rows if not r["paragraph_no"] and not r["item_no"]]  # 조 머리(맥락)
        rows = head + wanted if wanted else []
    if not rows:
        typer.echo(f"확인 불가: {name} 제{article_no}조 조문이 저장소에 없습니다.", err=True)
        raise typer.Exit(1)

    head = rows[0]
    typer.echo(
        f"{head['law_name']} (시행일 {head['effective_date']}, 키 접두어 {head['law_code']})"
    )
    indent = {"article": 0, "paragraph": 1, "item": 2, "subitem": 3}
    for r in rows:
        level = (
            "subitem" if r["subitem_no"]
            else "item" if r["item_no"]
            else "paragraph" if r["paragraph_no"]
            else "article"
        )  # fmt: skip
        typer.echo("  " * indent[level] + r["text"])
    typer.echo(f"\n{DISCLAIMER} 기준일: {head['effective_date']}")


def _semantic_index(store: Store):
    """의미 검색 인덱스를 만든다. extra 미설치 등으로 쓸 수 없으면 (None, 사유)."""
    try:
        from lexguard.retriever.embedder import SentenceTransformerEmbedder
        from lexguard.retriever.semantic import SemanticIndex

        return SemanticIndex(store, SentenceTransformerEmbedder()), ""
    except ImportError:
        return None, "semantic extra가 설치되지 않음 (uv sync --extra semantic)"


@app.command()
def index(db: Path = typer.Option(DEFAULT_DB, help="SQLite DB 경로")) -> None:
    """의미 검색용 임베딩을 생성한다 (없는 것만 계산). 처음에는 모델을 내려받는다."""
    store = Store(db)
    try:
        semantic, why = _semantic_index(store)
        if semantic is None:
            typer.echo(f"의미 검색을 쓸 수 없습니다: {why}", err=True)
            raise typer.Exit(1)
        n = semantic.build(
            progress=lambda done, total: typer.echo(f"\r임베딩 {done}/{total}", nl=False, err=True)
        )
        typer.echo(f"\n[완료] 새로 임베딩한 단위 {n}개 (모델 {semantic.embedder.name})")
    finally:
        store.close()


@app.command()
def search(
    query: str = typer.Argument(..., help="자연어 질문 또는 키워드 (약칭, '개보법 제29조' 가능)"),
    law: list[str] | None = typer.Option(None, "--law", help="법령명/약칭으로 제한 (반복 가능)"),
    as_of: str | None = typer.Option(None, help="기준일 YYYY-MM-DD (기본: 현행)"),
    top_k: int = typer.Option(8, help="반환 개수"),
    no_semantic: bool = typer.Option(False, help="의미 검색을 끄고 키워드만 사용"),
    as_json: bool = typer.Option(False, "--json", help="JSON으로 출력"),
    db: Path = typer.Option(DEFAULT_DB, help="SQLite DB 경로"),
) -> None:
    """저장된 조문에서 관련 조문을 찾는다 (키워드 + 의미 검색, RRF 결합)."""
    store = Store(db)
    try:
        semantic = None
        if not no_semantic:
            semantic, why = _semantic_index(store)
            if semantic is not None and not semantic.is_built():
                why, semantic = "임베딩 인덱스가 없음 (lexguard index 실행)", None
            if semantic is None:
                typer.echo(f"[안내] 키워드 검색만 사용합니다: {why}", err=True)
        results = Retriever(store, load_aliases(), semantic).search(query, law, as_of, top_k)
    finally:
        store.close()
    if as_json:
        typer.echo(json.dumps([r.to_dict() for r in results], ensure_ascii=False, indent=2))
        return
    if not results:
        typer.echo("확인 불가: 관련 조문을 찾지 못했습니다.")
    for i, r in enumerate(results, 1):
        typer.echo(
            f"[{i}] {r.law_name} {r.article} — 키 {r.key} · 시행일 {r.effective_date} "
            f"· {'+'.join(r.sources)}"
        )
        text = r.text.replace("\n", " ")
        typer.echo("    " + (text if len(text) <= 160 else text[:160] + "…"))
    typer.echo(f"\n{DISCLAIMER}")


@app.command()
def verify(
    path: Path = typer.Argument(..., help="인용 JSON 파일 (배열 또는 {'citations': [...]})"),
    as_of: str | None = typer.Option(None, help="기준일 YYYY-MM-DD (기본: 현행)"),
    as_json: bool = typer.Option(False, "--json", help="JSON으로 출력"),
    db: Path = typer.Option(DEFAULT_DB, help="SQLite DB 경로"),
) -> None:
    """인용(key·quote 등)이 저장된 조문 원문과 일치하는지 검증한다."""
    data = json.loads(path.read_text(encoding="utf-8"))
    citations = data["citations"] if isinstance(data, dict) else data
    store = Store(db)
    try:
        report = verify_citations(store, citations, as_of)
    finally:
        store.close()
    if as_json:
        typer.echo(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        for r in report.results:
            mark = "OK  " if r.valid else "FAIL"
            extra = f" → {r.matched_key}" if r.valid and r.matched_key != r.key else ""
            typer.echo(f"[{mark}] {r.key}{extra} — {r.reason}")
        typer.echo(
            f"\n유효 {report.valid_count}/{len(report.results)}건, 권고 status: {report.status}"
        )
        typer.echo(f"{report.disclaimer} 기준일: {report.as_of}")
    if not report.all_valid:
        raise typer.Exit(1)


@app.command()
def serve(
    db: Path = typer.Option(DEFAULT_DB, help="SQLite DB 경로"),
    no_semantic: bool = typer.Option(False, help="의미 검색 모델을 올리지 않고 키워드만 사용"),
) -> None:
    """MCP 서버를 stdio로 실행한다 (Claude Desktop / Claude Code에서 호출)."""
    from lexguard.mcp_server import create_server

    create_server(db, semantic=not no_semantic).run()
