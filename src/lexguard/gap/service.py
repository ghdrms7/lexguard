"""갭 분석 서버 로직 (F6). 도구 두 개를 결정적 코드로 구현한다.

서버는 후보를 모으고 판정을 검증해 엑셀로 만든다. 충족 여부의 판단은 MCP 클라이언트(Claude)가 한다.
"""

import math
import threading
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import date
from pathlib import Path

from lexguard.config import DEFAULT_REQ_DIR, DISCLAIMER, REPORTS_DIR
from lexguard.evaluation.score import keys_related
from lexguard.evaluation.sheet import key_label
from lexguard.gap.candidates import find_candidates
from lexguard.gap.document import Clause, DocumentError, GuidelineDocument, load_document
from lexguard.gap.report import FAILED, MISSING, VERDICTS, Meta, Row, counts, save_workbook
from lexguard.prompts import GAP_REVIEW_VERSION
from lexguard.requirements.models import Requirement, RequirementError, load_requirements
from lexguard.retriever.semantic import SemanticIndex
from lexguard.store import Store
from lexguard.verifier.verify import normalize_ws, verify_citations

DEFAULT_PAGE_SIZE = 8
MAX_PAGE_SIZE = 20
TOP_K = 4


def _err(message: str, **extra) -> dict:
    return {"status": "error", "message": message, **extra}


class GapService:
    def __init__(
        self,
        store: Store,
        aliases: dict[str, str],
        requirements_dir: Path | str = DEFAULT_REQ_DIR,
        reports_dir: Path | str = REPORTS_DIR,
        semantic_provider: Callable[[], SemanticIndex | None] | None = None,
        lock: AbstractContextManager | None = None,
        today: Callable[[], date] = date.today,
    ):
        self.store = store
        self.aliases = aliases
        self.requirements_dir = Path(requirements_dir)
        self.reports_dir = Path(reports_dir)
        self._semantic_provider = semantic_provider or (lambda: None)
        self._lock = lock or threading.RLock()
        self._today = today
        self._vector_cache: dict[tuple[str, str], dict[str, list[float]]] = {}
        # 분할 제출된 판정: (문서 해시, 법령 제한) -> {req_id: (판정, 검증 실패 사유)}
        self._pending: dict[tuple[str, tuple[str, ...]], dict[str, tuple[dict, list[str]]]] = {}

    # ---- 공통 -------------------------------------------------------------

    def _scope(self, laws: list[str] | None) -> tuple[list[Requirement], dict | None]:
        """대상 요건 목록. laws가 있으면 그 법령을 근거로 하는 요건만. 오류면 (빈 목록, 오류 dict)."""
        try:
            requirements = load_requirements(self.requirements_dir)
        except (RequirementError, OSError) as e:
            return [], _err(f"요건 파일을 읽을 수 없습니다: {e}")
        if not requirements:
            return [], _err("요건이 없습니다. data/requirements/*.yaml을 확인하세요.")
        if not laws:
            return requirements, None
        names = self.store.law_names()
        by_alias = {n.replace(" ", ""): c for c, n in names.items()}
        for alias, target in self.aliases.items():
            for code, name in names.items():
                if name == target:
                    by_alias[alias.replace(" ", "")] = code
        codes = set()
        for law in laws:
            code = by_alias.get(str(law).replace(" ", "")) or (law if law in names else None)
            if code is None:
                return [], _err(
                    f"수집되지 않은 법령입니다: {law}", available_laws=sorted(names.values())
                )
            codes.add(code)
        return [r for r in requirements if codes & {k.split(":")[0] for k in r.source_keys}], None

    def _law_sources(self, req: Requirement, versions: dict[str, str]) -> list[dict]:
        sources = []
        for key in req.source_keys:
            parts = key.split(":")
            eff = versions.get(parts[0]) if len(parts) == 5 else None
            rows = self.store.get_descendants(key, eff) if eff else []
            if not rows:
                sources.append({"key": key, "status": "not_found", "text": ""})
                continue
            sources.append({
                "key": key,
                "law_name": rows[0]["law_name"],
                "article": key_label(key, rows[0]["law_name"]),
                "effective_date": eff,
                "text": "\n".join(r["text"] for r in rows),
            })  # fmt: skip
        return sources

    def _vectors(self, doc: GuidelineDocument):
        """의미 검색이 준비되었으면 (임베더, 조항 벡터). 아니면 (None, None)."""
        index = self._semantic_provider()
        if index is None:
            return None, None
        key = (doc.sha256, index.embedder.name)
        if key not in self._vector_cache:
            vectors = index.embedder.embed([c.text for c in doc.clauses])
            self._vector_cache[key] = {c.id: v for c, v in zip(doc.clauses, vectors, strict=True)}
        return index.embedder, self._vector_cache[key]

    # ---- get_gap_context --------------------------------------------------

    def get_gap_context(
        self,
        file_path: str,
        laws: list[str] | None = None,
        page: int = 1,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> dict:
        try:
            doc = load_document(file_path)
        except DocumentError as e:
            return _err(str(e))
        page_size = max(1, min(int(page_size), MAX_PAGE_SIZE))
        with self._lock:
            requirements, error = self._scope(laws)
            if error:
                return error
            pages = math.ceil(len(requirements) / page_size)
            if not 1 <= page <= pages:
                return _err(f"page는 1~{pages} 범위여야 합니다 (받은 값: {page})", pages=pages)
            chunk = requirements[(page - 1) * page_size : page * page_size]
            versions = self.store.active_versions(None)
            embedder, vectors = self._vectors(doc)
            query_vectors = (
                embedder.embed([f"{r.title} {r.check_point}" for r in chunk]) if embedder else None
            )
            items = []
            used: dict[str, Clause] = {}
            for i, req in enumerate(chunk):
                candidates = find_candidates(
                    req,
                    doc.clauses,
                    top_k=TOP_K,
                    clause_vectors=vectors,
                    query_vector=query_vectors[i] if query_vectors else None,
                )
                used.update({c.clause.id: c.clause for c in candidates})
                warnings = []
                if not req.reviewed:
                    warnings.append("미검토 요건: 사람이 확정하기 전 초안이다. 판정에 참고만 한다.")
                items.append({
                    "req_id": req.req_id,
                    "title": req.title,
                    "category": req.category,
                    "applies_to": req.applies_to,
                    "requirement_text": req.requirement_text,
                    "check_point": req.check_point,
                    "reviewed": req.reviewed,
                    "warnings": warnings,
                    "law_sources": self._law_sources(req, versions),
                    "candidates": [c.to_dict() for c in candidates],
                })  # fmt: skip
        guidance = [
            "요건마다 판정 하나를 만든다. 판단 근거는 이 응답의 law_sources와 clauses 원문뿐이다.",
            "candidates는 요건별 후보 조항의 clause_id이고, 본문은 clauses에서 clause_id로 찾는다.",
            "지침에서 해당 내용을 찾지 못하면 '미충족'(지침에 근거 없음)으로 판정한다. 기억으로 보완하지 않는다.",
            (
                "페이지를 처리할 때마다 save_gap_report(finalize=false)로 그 페이지의 판정을 제출해 "
                "검증 결과를 확인하고, 마지막 페이지를 제출할 때 finalize=true로 엑셀을 만든다."
            ),
        ]
        if page < pages:
            guidance.append(f"다음 페이지(page={page + 1})를 이어서 가져온다. 전체 {pages}페이지.")
        if embedder is None:
            guidance.append(
                "의미 검색이 준비되지 않아 키워드로만 후보를 골랐다. 후보가 부족하면 그렇게 밝힌다."
            )
        return {
            "status": "ok",
            "document": {
                "name": doc.name,
                "path": str(doc.path),
                "sha256": doc.sha256[:12],
                "clause_count": len(doc.clauses),
            },
            "page": page,
            "pages": pages,
            "page_size": page_size,
            "total_requirements": len(requirements),
            "semantic_used": embedder is not None,
            "requirements": items,
            "clauses": [used[cid].to_dict() for cid in sorted(used)],
            "guidance": guidance,
            "notice": f"{DISCLAIMER} 기준일: {self._today().isoformat()}",
        }

    # ---- save_gap_report --------------------------------------------------

    def _check_judgment(self, j: dict, req: Requirement, doc: GuidelineDocument) -> list[str]:
        """판정 하나의 검증 실패 사유 목록 (비어 있으면 통과)."""
        reasons = []
        verdict = str(j.get("verdict") or "").strip()
        if verdict not in VERDICTS:
            reasons.append(f"허용되지 않은 판정 '{verdict}' ({'/'.join(VERDICTS)} 중 하나여야 함)")
        if not str(j.get("reason") or "").strip():
            reasons.append("사유가 비어 있음")

        citations = j.get("law_citations")
        if (
            not isinstance(citations, list)
            or not citations
            or not all(isinstance(c, dict) for c in citations)
        ):
            reasons.append("법 근거 인용(law_citations)이 없음")
        else:
            report = verify_citations(self.store, citations)
            reasons += [f"법 인용 무효 {r.key}: {r.reason}" for r in report.results if not r.valid]
            if not any(
                keys_related(str(c.get("key", "")), key)
                for c in citations
                for key in req.source_keys
            ):
                reasons.append(f"요건의 근거 조문({', '.join(req.source_keys)})을 인용하지 않음")

        guideline = j.get("guideline")
        if guideline in (None, "", {}):
            if verdict in ("충족", "부분충족"):
                reasons.append(
                    "지침 근거(guideline)가 없음: 충족/부분충족 판정에는 지침 원문 인용이 필요"
                )
        elif not isinstance(guideline, dict):
            reasons.append("guideline은 {clause_id, quote} 형태여야 함")
        else:
            clause = doc.clause(str(guideline.get("clause_id") or "").strip())
            quote = normalize_ws(str(guideline.get("quote") or ""))
            if clause is None:
                reasons.append(f"지침에 없는 조항 ID '{guideline.get('clause_id')}'")
            elif not quote:
                reasons.append("지침 quote가 비어 있음")
            elif quote not in normalize_ws(clause.text):
                reasons.append(f"지침 quote가 조항 {clause.id}의 원문에 없음")
        return reasons

    def save_gap_report(
        self,
        document: str,
        judgments: list[dict],
        model: str = "",
        laws: list[str] | None = None,
        finalize: bool = True,
    ) -> dict:
        """판정을 검증해 모아 두고, finalize이면 엑셀을 만든다.

        finalize=False이면 이번 판정만 검증해 결과를 돌려주고 서버 메모리에 쌓아 둔다 (페이지별 제출).
        같은 req_id를 다시 제출하면 이전 제출을 대체한다 (검증 실패 항목을 고쳐 다시 낼 수 있다).
        """
        if not isinstance(judgments, list) or not all(isinstance(j, dict) for j in judgments):
            return _err("judgments는 판정 객체의 목록이어야 합니다")
        try:
            doc = load_document(document)
        except DocumentError as e:
            return _err(str(e))

        with self._lock:
            requirements, error = self._scope(laws)
            if error:
                return error
            by_id = {r.req_id: r for r in requirements}
            pending_key = (doc.sha256, tuple(sorted(laws or [])))
            pending = self._pending.setdefault(pending_key, {})
            this_call, failures, duplicates, unknown = set(), [], [], []
            for j in judgments:
                req_id = str(j.get("req_id") or "").strip()
                req = by_id.get(req_id)
                if req is None:
                    unknown.append(req_id or "(req_id 없음)")
                    continue
                if req_id in this_call:
                    duplicates.append(req_id)
                    continue
                this_call.add(req_id)
                reasons = self._check_judgment(j, req, doc)
                pending[req_id] = (j, reasons)
                if reasons:
                    failures.append({"req_id": req_id, "reasons": reasons})
            remaining = [r.req_id for r in requirements if r.req_id not in pending]

            if not finalize:
                return {
                    "status": "pending",
                    "accepted": len(this_call),
                    "failures": failures,
                    "unknown_req_ids": unknown,
                    "duplicate_req_ids": duplicates,
                    "judged_total": len(pending),
                    "remaining": remaining,
                    "guidance": [
                        "failures의 판정은 사유를 보고 고쳐서 같은 req_id로 다시 제출한다.",
                        "모든 페이지를 제출했으면 save_gap_report(finalize=true)로 엑셀을 만든다.",
                    ],
                    "notice": f"{DISCLAIMER} 기준일: {self._today().isoformat()}",
                }

            names = self.store.law_names()
            rows = []
            for req in requirements:
                if req.req_id in pending:
                    j, reasons = pending[req.req_id]
                    rows.append(self._row(req, j, reasons, doc, names))
                else:
                    rows.append(self._missing_row(req, names))
            all_failures = [
                {"req_id": req_id, "reasons": reasons}
                for req_id, (_, reasons) in pending.items()
                if reasons and req_id in by_id
            ]
            versions = self.store.active_versions(None)
            collected = {
                r["law_code"]: r["collected_at"]
                for r in self.store.conn.execute(
                    "SELECT law_code, MAX(collected_at) AS collected_at FROM articles "
                    "WHERE is_current = 1 GROUP BY law_code"
                )
            }
            law_versions = {
                names[code]: f"시행일 {eff} (수집 {collected.get(code, '?')})"
                for code, eff in versions.items()
            }
            self._pending.pop(pending_key, None)

        meta = Meta(
            as_of=self._today().isoformat(),
            document=doc.name,
            document_sha256=doc.sha256,
            model=model.strip(),
            prompt_version=GAP_REVIEW_VERSION,
            law_versions=law_versions,
            unreviewed=[r.req_id for r in requirements if not r.reviewed],
            failed=[f["req_id"] for f in all_failures] + [f"미지정 ID {u}" for u in unknown],
            missing=[r.req_id for r in rows if r.state == MISSING],
        )
        path = save_workbook(
            rows, meta, self.reports_dir, Path(doc.name).stem, self._today().strftime("%Y%m%d")
        )
        return {
            "status": "saved",
            "excel_path": str(path),
            "counts": counts(rows),
            "failures": all_failures,
            "missing": meta.missing,
            "unknown_req_ids": unknown,
            "duplicate_req_ids": duplicates,
            "unreviewed": meta.unreviewed,
            "notice": f"{DISCLAIMER} 기준일: {meta.as_of}",
        }

    # ---- 행 만들기 --------------------------------------------------------

    def _law_ref(self, req: Requirement, names: dict[str, str]) -> tuple[str, str]:
        refs, law_name = [], ""
        for key in req.source_keys:
            name = names.get(key.split(":")[0], key.split(":")[0])
            law_name = law_name or name
            refs.append(key_label(key, name))
        return ", ".join(refs), law_name

    def _row(self, req, j, reasons, doc, names) -> Row:
        ref, law_name = self._law_ref(req, names)
        verdict = str(j.get("verdict") or "").strip()
        g = j.get("guideline") if isinstance(j.get("guideline"), dict) else {}
        clause = doc.clause(str(g.get("clause_id") or "").strip()) if g else None
        guideline_ref = ""
        if g:
            where = f"{clause.label} [{clause.id}]" if clause else f"[{g.get('clause_id')}]"
            guideline_ref = f"{where} “{str(g.get('quote') or '').strip()}”"
        return Row(
            req_id=req.req_id, law_ref=ref, law_name=law_name, requirement=req.requirement_text,
            guideline_ref=guideline_ref, state=FAILED if reasons else verdict,
            reason=str(j.get("reason") or "").strip(),
            recommendation=str(j.get("recommendation") or "").strip(),
            verification="실패: " + "; ".join(reasons) if reasons else "확인됨",
            submitted=verdict or "(없음)", reviewed=req.reviewed,
        )  # fmt: skip

    def _missing_row(self, req, names) -> Row:
        ref, law_name = self._law_ref(req, names)
        return Row(
            req_id=req.req_id, law_ref=ref, law_name=law_name, requirement=req.requirement_text,
            guideline_ref="", state=MISSING, reason="", recommendation="",
            verification="판정이 제출되지 않음", submitted="(없음)", reviewed=req.reviewed,
        )  # fmt: skip
