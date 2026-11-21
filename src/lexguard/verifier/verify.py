"""인용 검증 (F4). LLM 없이 DB 조회와 문자열 비교만으로 판정한다."""

import re
from dataclasses import asdict, dataclass
from datetime import date

from lexguard.config import DISCLAIMER
from lexguard.store import Store

_LABEL = re.compile(
    r"^\s*제\s*(?P<art>\d+)\s*조(?:\s*의\s*(?P<art_sub>\d+))?"
    r"(?:\s*제\s*(?P<para>\d+)\s*항)?"
    r"(?:\s*제\s*(?P<item>\d+)\s*호(?:\s*의\s*(?P<item_sub>\d+))?)?"
    r"(?:\s*(?P<sub>[가-힣])\s*목)?\s*$"
)


@dataclass
class CitationResult:
    key: str
    valid: bool
    reason: str
    matched_key: str = ""  # quote가 실제로 확인된 단위의 키
    effective_date: str = ""  # 검증에 사용한 버전의 시행일


@dataclass
class VerifyReport:
    results: list[CitationResult]
    as_of: str
    status: str  # answered | not_found (권고)
    disclaimer: str

    @property
    def valid_count(self) -> int:
        return sum(r.valid for r in self.results)

    @property
    def all_valid(self) -> bool:
        return bool(self.results) and all(r.valid for r in self.results)

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "valid_count": self.valid_count,
            "total": len(self.results),
            "as_of": self.as_of,
            "results": [asdict(r) for r in self.results],
            "disclaimer": self.disclaimer,
        }


def normalize_ws(text: str) -> str:
    """연속 공백·줄바꿈을 한 칸으로 줄인다."""
    return re.sub(r"\s+", " ", text).strip()


def _label_matches_key(label: str, key_parts: list[str]) -> bool | None:
    """'제29조 제1항' 표기가 키와 맞는지. 해석할 수 없는 표기면 None.

    표기에 있는 계층만 비교한다 (표기가 키보다 덜 구체적인 것은 허용).
    """
    m = _LABEL.match(label)
    if not m:
        return None
    article = f"{m['art']}-{m['art_sub']}" if m["art_sub"] else m["art"]
    item = None
    if m["item"]:
        item = f"{m['item']}-{m['item_sub']}" if m["item_sub"] else m["item"]
    _, key_article, key_para, key_item, key_sub = key_parts
    pairs = [(article, key_article), (m["para"], key_para), (item, key_item), (m["sub"], key_sub)]
    return all(want is None or want == have for want, have in pairs)


def label_to_key(law_code: str, label: str) -> str | None:
    """'제29조 제1항' 표기를 키('PIPA:29:1::')로 바꾼다. 해석할 수 없으면 None."""
    m = _LABEL.match(label)
    if not m:
        return None
    article = f"{m['art']}-{m['art_sub']}" if m["art_sub"] else m["art"]
    item = ""
    if m["item"]:
        item = f"{m['item']}-{m['item_sub']}" if m["item_sub"] else m["item"]
    return ":".join([law_code, article, m["para"] or "", item, m["sub"] or ""])


def _find_quote(store: Store, key: str, effective_date: str, quote: str) -> tuple[str, str]:
    """quote가 있는 단위의 (키, 비고). 없으면 ("", "")."""
    rows = store.get_descendants(key, effective_date)
    for r in rows:  # 본인 → 하위 단위 순서
        if quote in normalize_ws(r["text"]):
            return r["key"], ("" if r["key"] == key else "하위 단위에서 확인됨")
    joined = normalize_ws(" ".join(r["text"] for r in rows))
    if quote in joined:  # 조 머리와 항에 걸친 인용 등
        return key, "여러 단위에 걸친 인용"
    return "", ""


def verify_one(store: Store, citation: dict, versions: dict[str, str]) -> CitationResult:
    key = str(citation.get("key", "")).strip()

    def invalid(reason: str, eff: str = "") -> CitationResult:
        return CitationResult(key, False, reason, effective_date=eff)

    parts = key.split(":")
    if len(parts) != 5:
        return invalid("키 형식 오류 (법령코드:조:항:호:목 형태여야 함)")
    code = parts[0]
    eff = versions.get(code)
    if eff is None:
        known = store.conn.execute("SELECT 1 FROM articles WHERE law_code = ?", (code,)).fetchone()
        return invalid("기준일에 해당하는 법령 버전이 없음" if known else "존재하지 않는 법령 코드")
    row = store.get_unit(key, eff)
    if row is None:
        if store.key_exists(key):
            return invalid("기준일 버전에는 없고 다른(구법) 버전에만 존재하는 조문", eff)
        return invalid("존재하지 않는 조문 키", eff)

    cited_date = str(citation.get("effective_date") or "").strip()
    if cited_date and cited_date != eff:
        old = store.get_unit(key, cited_date)
        reason = "비현행(구법) 버전 인용" if old else "시행일 불일치"
        return invalid(f"{reason}: 인용 {cited_date}, 기준 {eff}", eff)

    law_name = str(citation.get("law_name") or "").strip()
    if law_name and law_name.replace(" ", "") != row["law_name"].replace(" ", ""):
        return invalid(f"법령명 불일치: 인용 '{law_name}', 키의 법령 '{row['law_name']}'", eff)

    label = str(citation.get("article") or "").strip()
    if label:
        ok = _label_matches_key(label, parts)
        if ok is None:
            return invalid(f"조문 표기를 해석할 수 없음: '{label}'", eff)
        if not ok:
            return invalid(f"조문 표기와 키가 일치하지 않음: '{label}' ↔ {key}", eff)

    quote = normalize_ws(str(citation.get("quote") or ""))
    if not quote:
        return invalid("quote가 비어 있음", eff)
    matched, note = _find_quote(store, key, eff, quote)
    if not matched:
        return invalid("quote가 해당 조문 원문에 없음", eff)
    return CitationResult(key, True, note or "확인됨", matched_key=matched, effective_date=eff)


def verify_citations(store: Store, citations: list[dict], as_of: str | None = None) -> VerifyReport:
    """인용 목록을 검증한다. 유효한 인용이 하나도 없으면 not_found를 권고한다."""
    versions = store.active_versions(as_of)
    results = [verify_one(store, c, versions) for c in citations]
    status = "answered" if any(r.valid for r in results) else "not_found"
    return VerifyReport(results, as_of or date.today().isoformat(), status, DISCLAIMER)
