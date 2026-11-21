"""MCP 서버 (F8). 얇은 어댑터: 실제 로직은 service.py에 있다.

stdio 전송에서는 stdout이 프로토콜 채널이므로 이 모듈은 stdout에 출력하지 않는다.
"""

import os
import sys
import threading
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from lexguard.audit import AuditLog
from lexguard.config import AUDIT_LOG, DEFAULT_DB, load_aliases
from lexguard.gap.service import GapService
from lexguard.prompts import load_prompt, render_gap_review, render_law_qa
from lexguard.service import LexGuardService
from lexguard.store import Store
from lexguard.watcher.service import AmendmentService

INSTRUCTIONS = (
    "정보보안·개인정보 법령 조문 검색·원문 조회·인용 검증 서버. "
    "법령 텍스트는 법제처 API 원문만 제공한다. 답변할 때는 law_qa prompt의 규칙을 따르고 "
    "최종 답변 전에 verify_citations를 호출한다. 결과는 검토 보조 자료이며 법률 자문이 아니다."
)
_READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
# save_gap_report는 reports/ 아래에 새 엑셀 파일을 만든다 (기존 파일을 덮어쓰지 않는다)
_WRITES_REPORT = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)


def build_server(
    service: LexGuardService,
    audit: AuditLog,
    gap: GapService | None = None,
    watcher: AmendmentService | None = None,
) -> FastMCP:
    """서비스를 MCP 도구·prompt로 노출한다."""
    mcp = FastMCP("lexguard", instructions=INSTRUCTIONS)

    def audited(tool: str, args: dict, result: dict) -> dict:
        try:
            audit.record(tool, args, result)
        except OSError as e:  # 로그 실패가 조회 결과를 막아서는 안 된다
            print(f"[lexguard] 감사 로그 기록 실패: {e}", file=sys.stderr)
        return result

    @mcp.tool(annotations=_READ_ONLY)
    def search_law(
        query: str, laws: list[str] | None = None, as_of: str | None = None, top_k: int = 8
    ) -> dict[str, Any]:
        """저장된 법령 조문에서 질문과 관련된 조문을 찾는다 (키워드 + 의미 검색).

        Args:
            query: 자연어 질문 또는 키워드. 약칭("개보법")과 "개보법 제29조" 같은 조문 지정도 가능.
            laws: 검색 대상 법령명/약칭 목록. 생략하면 전체.
            as_of: 기준일 YYYY-MM-DD. 생략하면 현행.
            top_k: 반환 개수 (1~30, 기본 8).

        반환: results(key, law_name, article, text, effective_date, sources), evidence
        (none/weak/ok), unsupported_laws, guidance. 수집되지 않은 법령은 근거로 쓸 수 없다.
        """
        args = {"query": query, "laws": laws, "as_of": as_of, "top_k": top_k}
        return audited("search_law", args, service.search_law(query, laws, as_of, top_k))

    @mcp.tool(annotations=_READ_ONLY)
    def get_article(
        law_name: str, article: str, as_of: str | None = None, paragraph: int | None = None
    ) -> dict[str, Any]:
        """조문 원문(조·항·호·목 단위)과 시행일을 가져온다.

        Args:
            law_name: 법령명 또는 약칭 (예: "개인정보 보호법", "개보법").
            article: 조 번호 (예: "29", "제7조의2").
            as_of: 기준일 YYYY-MM-DD. 생략하면 현행.
            paragraph: 특정 항만 볼 때의 항 번호.
        """
        args = {"law_name": law_name, "article": article, "as_of": as_of, "paragraph": paragraph}
        return audited(
            "get_article", args, service.get_article(law_name, article, as_of, paragraph)
        )

    @mcp.tool(annotations=_READ_ONLY)
    def verify_citations(
        citations: list[dict[str, Any]], as_of: str | None = None
    ) -> dict[str, Any]:
        """인용이 저장된 조문 원문과 일치하는지 검증한다. 최종 답변 전에 반드시 호출한다.

        Args:
            citations: 인용 목록. 각 항목은 key, law_name, article, effective_date, quote.
            as_of: 기준일 YYYY-MM-DD. 생략하면 현행.

        반환: 인용별 valid/invalid와 사유, 유효 건수, 권고 status(answered/not_found).
        """
        args = {"citations": citations, "as_of": as_of}
        return audited("verify_citations", args, service.verify_citations(citations, as_of))

    @mcp.prompt(
        name="law_qa",
        description="법령 질의 답변 규칙: 도구로 받은 원문만 근거로 인용하고 verify_citations를 호출한다",
    )
    def law_qa(question: str = "") -> str:
        return render_law_qa(question)

    @mcp.prompt(
        name="requirement_draft",
        description="요건 초안 작성 규칙: 조문 원문을 점검 가능한 요건으로 나누고 수치를 원문 그대로 쓴다",
    )
    def requirement_draft() -> str:
        return load_prompt("requirement_draft")

    if gap is not None:

        @mcp.tool(annotations=_READ_ONLY)
        def get_gap_context(
            file_path: str, laws: list[str] | None = None, page: int = 1, page_size: int = 8
        ) -> dict[str, Any]:
            """사내 지침(.md/.txt)과 법 요건을 대조할 자료를 페이지 단위로 만든다.

            Args:
                file_path: 분석할 지침 문서의 로컬 경로.
                laws: 이 법령을 근거로 하는 요건만 (예: ["안전성 확보조치 기준"]). 생략하면 전체.
                page: 페이지 번호 (1부터). 응답의 pages까지 모두 가져와야 한다.
                page_size: 페이지당 요건 수 (1~20, 기본 8).

            반환: 요건마다 요건 문장, 점검 포인트, 법 원문(law_sources), 지침 후보 조항(candidates).
            지침 문서 전체는 돌려주지 않고 요건과 관련된 후보 조항만 준다.
            """
            args = {"file_path": file_path, "laws": laws, "page": page, "page_size": page_size}
            return audited(
                "get_gap_context", args, gap.get_gap_context(file_path, laws, page, page_size)
            )

        @mcp.tool(annotations=_WRITES_REPORT)
        def save_gap_report(
            document: str,
            judgments: list[dict[str, Any]],
            model: str = "",
            laws: list[str] | None = None,
            finalize: bool = True,
        ) -> dict[str, Any]:
            """요건별 판정을 검증하고, 마지막 제출에서 갭 분석 엑셀(요약/상세/메타)을 만든다.

            Args:
                document: get_gap_context에 쓴 지침 문서 경로.
                judgments: 판정 목록. 항목 형식은 gap_review prompt 참고
                    (req_id, verdict, reason, guideline{clause_id, quote}, law_citations[], recommendation).
                model: 판정한 모델 이름 (메타 시트에 기록, 서버가 검증하지는 않음).
                laws: get_gap_context에 쓴 laws와 같은 값.
                finalize: false이면 이번 판정만 검증해 서버에 쌓아 두고(페이지별 제출), true이면 쌓인
                    판정과 함께 엑셀을 만든다. 같은 req_id를 다시 내면 이전 제출을 대체한다.

            법 인용과 지침 quote를 원문과 대조해, 통과하지 못한 판정은 '검증 실패'로 표시한다.
            제출되지 않은 요건은 '판정 누락'으로 표시한다.
            """
            args = {
                "document": document,
                "judgments": judgments,
                "model": model,
                "laws": laws,
                "finalize": finalize,
            }
            result = gap.save_gap_report(document, judgments, model, laws, finalize)
            return audited("save_gap_report", args, result)

        @mcp.prompt(
            name="gap_review",
            description="지침 갭 분석 규칙: 요건별 판정 기준, 인용 규칙, save_gap_report 호출 절차",
        )
        def gap_review(file_path: str = "") -> str:
            return render_gap_review(file_path)

    if watcher is not None:

        @mcp.tool(annotations=_READ_ONLY)
        def get_amendment_history(law_name: str, article: str | None = None) -> dict[str, Any]:
            """저장된 시행일 버전 사이의 개정 이력과 신·구 조문을 보여준다.

            Args:
                law_name: 법령명 또는 약칭 (예: "개인정보 보호법", "개보법").
                article: 조 번호 (예: "29", "제7조의2"). 생략하면 버전 간 변경된 조 번호만 요약.

            반환: versions(시행일·상태: 현행/연혁/시행예정), changes(버전 쌍별 변경). article을 주면
            단위별 old_text/new_text와 바뀐 구간(diff). 원문은 법제처 API 수집본이며 저장된 버전만 비교한다.
            """
            args = {"law_name": law_name, "article": article}
            return audited(
                "get_amendment_history", args, watcher.get_amendment_history(law_name, article)
            )

        @mcp.tool(annotations=_WRITES_REPORT)
        def watch_amendments(
            since: str | None = None, guideline: str | None = None
        ) -> dict[str, Any]:
            """since 이후 시행되는 개정(시행예정 포함)과 영향받는 요건을 찾아 리포트를 만든다.

            Args:
                since: 기준일 YYYY-MM-DD. 생략하면 30일 전.
                guideline: 사내 지침(.md/.txt) 경로. 주면 영향 요건마다 지침 후보 조항도 표시한다.

            저장된 버전만 비교한다(새 버전 수집은 CLI `lexguard watch`). reports/amendment_{날짜}.md를
            새로 만든다. 요건이 미검토이거나 개정 전 기준으로 쓰였으면 표시한다.
            """
            args = {"since": since, "guideline": guideline}
            return audited("watch_amendments", args, watcher.watch_amendments(since, guideline))

    return mcp


def create_server(db: Path | str | None = None, semantic: bool = True) -> FastMCP:
    """기본 구성(DB, 별칭, 감사 로그, 의미 검색 워밍업)으로 서버를 만든다."""
    store = Store(db or DEFAULT_DB, check_same_thread=False)
    provider = _start_semantic(store) if semantic else None
    aliases = load_aliases()
    service = LexGuardService(store, aliases, provider)
    gap = GapService(store, aliases, semantic_provider=provider, lock=service.lock)
    watcher = AmendmentService(store, aliases, lock=service.lock)
    return build_server(service, AuditLog(AUDIT_LOG), gap, watcher)


def _start_semantic(store: Store):
    """의미 검색 모델을 백그라운드에서 미리 올리고, 준비되면 인덱스를 돌려주는 함수를 만든다.

    모델 로드에 10초 이상 걸려 서버 시작을 막지 않으려는 것이다. 준비 전 검색은 키워드만 쓴다.
    """
    try:
        from lexguard.retriever.embedder import SentenceTransformerEmbedder
        from lexguard.retriever.semantic import SemanticIndex

        embedder = SentenceTransformerEmbedder()
        index = SemanticIndex(store, embedder)
    except ImportError:
        print("[lexguard] semantic extra 미설치: 키워드 검색만 사용", file=sys.stderr)
        return None

    ready = threading.Event()

    def warmup() -> None:
        try:
            embedder.embed(["워밍업"])
            ready.set()
        except Exception as e:  # noqa: BLE001 - 어떤 로드 실패든 키워드 검색으로 계속 동작
            print(f"[lexguard] 임베딩 모델 로드 실패: {e}", file=sys.stderr)

    threading.Thread(target=warmup, daemon=True).start()

    def provider():
        return index if ready.is_set() and index.is_built() else None

    return provider


def main() -> None:
    create_server(semantic=os.environ.get("LEXGUARD_NO_SEMANTIC") != "1").run()
