"""`lexguard gap-context`, `lexguard gap-report` 명령 (F6)."""

import json
from datetime import date
from pathlib import Path

import typer

from lexguard.config import DEFAULT_DB, DEFAULT_REQ_DIR, DISCLAIMER, REPORTS_DIR, load_aliases
from lexguard.gap.service import MAX_PAGE_SIZE, GapService
from lexguard.store import Store


def _semantic_provider(store: Store):
    """--semantic이면 의미 검색 인덱스를 돌려주는 함수를 만든다. 쓸 수 없으면 (None, 사유)."""
    try:
        from lexguard.retriever.embedder import SentenceTransformerEmbedder
        from lexguard.retriever.semantic import SemanticIndex

        index = SemanticIndex(store, SentenceTransformerEmbedder())
    except ImportError:
        return None, "semantic extra가 설치되지 않음 (uv sync --extra semantic)"
    return (lambda: index), ""


def gap_context(
    document: Path = typer.Argument(..., help="사내 지침 문서 (.md, .txt)"),
    laws: list[str] | None = typer.Option(
        None, "--law", help="이 법령을 근거로 하는 요건만 (반복 가능)"
    ),
    out: Path = typer.Option(None, help="저장할 마크다운 경로 (기본: 화면 출력)"),
    semantic: bool = typer.Option(
        False, "--semantic", help="의미 검색도 사용 (모델 로드에 수십 초)"
    ),
    db: Path = typer.Option(DEFAULT_DB, help="SQLite DB 경로"),
    req_dir: Path = typer.Option(DEFAULT_REQ_DIR, "--req-dir", help="요건 YAML 폴더"),
) -> None:
    """판정 없이 요건별 지침 후보 조항 매핑표를 만든다. 사람이 직접 검토할 때 쓴다."""
    store = Store(db)
    try:
        provider = None
        if semantic:
            provider, why = _semantic_provider(store)
            if provider is None:
                typer.echo(f"[안내] 키워드 검색만 사용합니다: {why}", err=True)
        service = GapService(store, load_aliases(), req_dir, semantic_provider=provider)
        lines, page, pages = [], 1, 1
        while page <= pages:
            result = service.get_gap_context(str(document), laws or None, page, MAX_PAGE_SIZE)
            if result["status"] != "ok":
                typer.echo(result["message"], err=True)
                raise typer.Exit(1)
            if page == 1:
                doc = result["document"]
                lines = [
                    f"# 갭 분석 후보 매핑표: {doc['name']}",
                    "",
                    f"> {DISCLAIMER} 기준일: {date.today().isoformat()}",
                    (
                        f"> 판정은 포함하지 않는다. 요건 {result['total_requirements']}개 ↔ "
                        f"지침 조항 {doc['clause_count']}개 후보 매핑이다."
                    ),
                    "",
                ]
            pages = result["pages"]
            clauses = {c["clause_id"]: c for c in result["clauses"]}
            for item in result["requirements"]:
                mark = "" if item["reviewed"] else " (미검토 요건)"
                lines += [f"## {item['req_id']} · {item['title']}{mark}", ""]
                lines += [f"- **점검 포인트:** {item['check_point']}"]
                lines += [
                    "- **법 근거:** "
                    + ", ".join(s.get("article", s["key"]) for s in item["law_sources"])
                ]
                if not item["candidates"]:
                    lines.append("- **지침 후보 조항:** 없음 (지침에 해당 내용이 없을 수 있다)")
                for c in item["candidates"]:
                    clause = clauses[c["clause_id"]]
                    snippet = clause["text"].replace("\n", " ")
                    lines.append(
                        f"- **후보 {clause['clause_id']}** {clause['label']}: {snippet[:160]}"
                    )
                lines.append("")
            page += 1
    finally:
        store.close()
    text = "\n".join(lines) + "\n"
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        typer.echo(f"[후보 매핑표] → {out}")
    else:
        typer.echo(text)


def gap_report(
    document: Path = typer.Argument(..., help="분석한 사내 지침 문서"),
    judgments: Path = typer.Argument(..., help="판정 JSON 파일 (배열 또는 {'judgments': [...]})"),
    model: str = typer.Option("", help="판정한 모델/작성자 이름 (메타 시트에 기록)"),
    laws: list[str] | None = typer.Option(
        None, "--law", help="gap-context에 쓴 법령 제한과 같은 값"
    ),
    out_dir: Path = typer.Option(REPORTS_DIR, "--out-dir", help="엑셀 저장 폴더"),
    db: Path = typer.Option(DEFAULT_DB, help="SQLite DB 경로"),
    req_dir: Path = typer.Option(DEFAULT_REQ_DIR, "--req-dir", help="요건 YAML 폴더"),
) -> None:
    """판정 JSON을 검증하고 갭 분석 엑셀을 만든다 (수동 모드)."""
    data = json.loads(judgments.read_text(encoding="utf-8"))
    items = data["judgments"] if isinstance(data, dict) else data
    store = Store(db)
    try:
        service = GapService(store, load_aliases(), req_dir, out_dir)
        result = service.save_gap_report(str(document), items, model, laws or None)
    finally:
        store.close()
    if result["status"] != "saved":
        typer.echo(result["message"], err=True)
        raise typer.Exit(1)
    typer.echo(f"[엑셀] {result['excel_path']}")
    typer.echo("판정별 건수: " + ", ".join(f"{k} {v}" for k, v in result["counts"].items() if v))
    for f in result["failures"]:
        typer.echo(f"[검증 실패] {f['req_id']}: {'; '.join(f['reasons'])}")
    if result["missing"]:
        typer.echo(f"[판정 누락] {len(result['missing'])}개: {', '.join(result['missing'][:10])}…")
    typer.echo(f"{DISCLAIMER} 기준일: {date.today().isoformat()}")
