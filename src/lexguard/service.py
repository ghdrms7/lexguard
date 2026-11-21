"""MCP와 무관한 서버 로직. 도구 3개를 순수 함수(메서드)로 구현한다.

모든 메서드는 JSON 직렬화 가능한 dict를 돌려주며 LLM을 호출하지 않는다.
"""

import re
import threading
from collections.abc import Callable

from lexguard.config import DISCLAIMER
from lexguard.retriever.query import parse_article_no
from lexguard.retriever.search import Retriever
from lexguard.retriever.semantic import SemanticIndex
from lexguard.store import Store
from lexguard.verifier.verify import verify_citations

_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_TOKEN_SPLIT = re.compile(r"[^가-힣]+")
_LAW_SUFFIXES = ("시행규칙", "시행령", "법률", "법")
# 조사. 긴 것부터 확인한다 ("근로기준법의", "근로기준법에서")
_JOSA = ("에서는", "에서", "으로", "에게", "에는", "까지", "부터", "상의", "로", "의", "은", "는",
         "이", "가", "을", "를", "에", "과", "와", "도", "만", "상")  # fmt: skip
# '법'으로 끝나지만 법령이 아닌 일반어
_NOT_LAW_SUFFIXES = ("방법", "기법", "수법", "용법", "문법", "불법", "합법", "위법", "적법",
                     "편법", "입법", "사법", "설법", "서법", "화법")  # fmt: skip


def detect_unsupported_laws(
    query: str, stored_names: list[str], aliases: dict[str, str]
) -> list[str]:
    """질의에서 법령명처럼 보이지만 저장소에 없는 표현을 찾는다 (힌트용, 정확하지 않음)."""
    known = {n.replace(" ", "") for n in stored_names}
    known |= {a.replace(" ", "") for a, target in aliases.items() if target in stored_names}
    found: list[str] = []
    for token in _TOKEN_SPLIT.split(query):
        candidates = [token] + [token[: -len(j)] for j in _JOSA if token.endswith(j)]
        stem = next((c for c in candidates if len(c) >= 2 and c.endswith(_LAW_SUFFIXES)), None)
        if stem is None or stem in _LAW_SUFFIXES or stem.endswith(_NOT_LAW_SUFFIXES):
            continue
        if any(stem in k for k in known) or stem in found:
            continue
        found.append(stem)
    return found


class LexGuardService:
    def __init__(
        self,
        store: Store,
        aliases: dict[str, str],
        semantic_provider: Callable[[], SemanticIndex | None] | None = None,
    ):
        self.store = store
        self.aliases = aliases
        self._semantic_provider = semantic_provider or (lambda: None)
        self._lock = threading.RLock()  # SQLite 연결을 여러 스레드가 함께 쓰지 않도록
        self.lock = self._lock  # 갭 분석 서비스가 같은 연결을 쓸 때 공유한다

    @staticmethod
    def _bad_date(as_of: str | None) -> dict | None:
        if as_of and not _ISO_DATE.fullmatch(as_of):
            return {
                "status": "error",
                "message": f"as_of는 YYYY-MM-DD 형식이어야 합니다: {as_of!r}",
            }
        return None

    def search_law(
        self,
        query: str,
        laws: list[str] | None = None,
        as_of: str | None = None,
        top_k: int = 8,
    ) -> dict:
        if err := self._bad_date(as_of):
            return err
        top_k = max(1, min(int(top_k), 30))
        with self._lock:
            semantic = self._semantic_provider()
            results = Retriever(self.store, self.aliases, semantic).search(
                query, laws, as_of, top_k
            )
            names = list(self.store.law_names().values())
        unsupported = detect_unsupported_laws(query, names, self.aliases)

        sources = {s for r in results for s in r.sources}
        if not results:
            evidence = "none"
        elif sources <= {"semantic"}:
            evidence = "weak"
        else:
            evidence = "ok"
        guidance = []
        if unsupported:
            guidance.append(
                f"질의의 {', '.join(unsupported)}은(는) 이 서버에 수집된 법령이 아닐 수 있습니다. "
                "해당 법령에 대해서는 근거를 제시할 수 없으므로 '확인 불가'로 답하세요."
            )
        if evidence == "none":
            guidance.append("관련 조문을 찾지 못했습니다. status는 not_found입니다.")
        elif evidence == "weak":
            guidance.append(
                "의미 검색으로만 찾은 약한 근거입니다. 조문이 질문에 직접 답하는지 원문으로 "
                "확인하고, 직접 답하지 않으면 '확인 불가'로 답하세요."
            )
        if semantic is None:
            guidance.append(
                "키워드 검색 결과만 포함됩니다 (서버 시작 직후 의미 검색 모델이 준비 중이거나 "
                "비활성). 근거가 부족하면 잠시 후 같은 질문으로 다시 검색하세요."
            )
        return {
            "query": query,
            "as_of": as_of or "현행",
            "semantic_ready": semantic is not None,
            "evidence": evidence,
            "unsupported_laws": unsupported,
            "guidance": guidance,
            "results": [r.to_dict() for r in results],
            "notice": DISCLAIMER,
        }

    def _resolve_law(self, law_name: str) -> tuple[str, str] | None:
        """법령명/약칭 → (법령코드, 정식 명칭). 공백 차이는 무시한다."""
        name = self.aliases.get(law_name.strip(), law_name.strip())
        for code, stored in self.store.law_names().items():
            if stored.replace(" ", "") == name.replace(" ", ""):
                return code, stored
        return None

    def get_article(
        self,
        law_name: str,
        article: str,
        as_of: str | None = None,
        paragraph: int | None = None,
    ) -> dict:
        if err := self._bad_date(as_of):
            return err
        article_no = parse_article_no(article)
        if article_no is None:
            return {"status": "error", "message": f"조 번호를 해석할 수 없습니다: {article!r}"}
        with self._lock:
            law = self._resolve_law(law_name)
            if law is None:
                return {
                    "status": "not_found",
                    "reason": f"저장되지 않은 법령입니다: {law_name!r}",
                    "available_laws": sorted(self.store.law_names().values()),
                    "notice": DISCLAIMER,
                }
            code, stored_name = law
            effective = self.store.active_versions(as_of).get(code)
            rows = self.store.get_article_version(code, article_no, effective) if effective else []
        if paragraph is not None:
            wanted = [r for r in rows if r["paragraph_no"] == str(paragraph)]
            head = [r for r in rows if not r["paragraph_no"] and not r["item_no"]]  # 조 머리(맥락)
            rows = head + wanted if wanted else []
        if not rows:
            return {
                "status": "not_found",
                "reason": f"{stored_name}에 제{article_no}조"
                + (f" 제{paragraph}항" if paragraph is not None else "")
                + "가 없습니다"
                + ("" if effective else " (기준일에 해당하는 버전 없음)"),
                "notice": DISCLAIMER,
            }
        head = rows[0]
        deleted = deleted_info(code, rows)
        return {
            "status": "found",
            "law_name": stored_name,
            "article_no": article_no,
            "article_title": head["article_title"],
            "effective_date": head["effective_date"],
            "promulgation_date": head["promulgation_date"],
            "source_url": head["source_url"],
            "units": [{"key": r["key"], "level": _level(r), "text": r["text"]} for r in rows],
            **({"deleted": deleted} if deleted else {}),
            "delegation": [],
            "delegation_note": "위임 관계 데이터는 아직 구축되지 않았습니다 (빈 목록은 '없음'이 아님).",
            "notice": DISCLAIMER,
        }

    def verify_citations(self, citations: list[dict], as_of: str | None = None) -> dict:
        if err := self._bad_date(as_of):
            return err
        if not isinstance(citations, list) or not all(isinstance(c, dict) for c in citations):
            return {"status": "error", "message": "citations는 객체의 배열이어야 합니다"}
        with self._lock:
            report = verify_citations(self.store, citations, as_of)
        return report.to_dict()


_DELETED_HEAD = re.compile(r"^제[\d조의\s]+\s*삭제\s*<(\d{4})\.(\d{1,2})\.(\d{1,2})>\s*$")
# 프로젝트 도메인 메모(docs/PRD.md): 법령 원문이 아니며, 대응 조항은 수집 데이터에 없다
_ICNA_MIGRATION_MEMO = (
    "프로젝트 도메인 메모(법령 원문 아님): 정보통신망법의 개인정보 관련 조항은 2020년 개정으로 "
    "개인정보 보호법으로 이관되었다. 이 서버의 수집 데이터에는 조항별 대응 관계가 없으므로, "
    "대응 조항을 추정하지 말고 search_law로 개인정보 보호법에서 같은 주제의 조문을 찾아 원문으로 확인한다."
)


def deleted_info(law_code: str, rows) -> dict | None:
    """조 머리가 '제N조 삭제 <날짜>'뿐인 조문이면 삭제 정보를 돌려준다 (본문은 DB 원문에서만)."""
    if len(rows) != 1:
        return None
    m = _DELETED_HEAD.match(rows[0]["text"].strip())
    if m is None:
        return None
    y, mo, d = (int(x) for x in m.groups())
    info = {
        "deleted_on": f"{y:04d}-{mo:02d}-{d:02d}",
        "notice": "삭제된 조문이다. 현행 조문이 아니므로 요건·근거로 인용할 수 없다.",
    }
    if law_code == "ICNA" and y == 2020:
        info["migration_memo"] = _ICNA_MIGRATION_MEMO
    return info


def _level(row) -> str:
    if row["subitem_no"]:
        return "subitem"
    if row["item_no"]:
        return "item"
    if row["paragraph_no"]:
        return "paragraph"
    return "article"
