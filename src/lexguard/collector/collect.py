"""수집 흐름: 목록 검색 → 정확 일치 확정 → 본문 수집 → 원본 보존 → 파싱 → 저장."""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from lexguard.collector.client import CollectorError, LawApiClient, SearchHit
from lexguard.config import LawSpec
from lexguard.parser.admrul import parse_admrul
from lexguard.parser.law import parse_law
from lexguard.parser.models import ParsedDoc, ParseError
from lexguard.store import Store

_DETAIL_URL = "https://www.law.go.kr/DRF/lawService.do?target={target}&{key}={vid}&type=HTML"


@dataclass(frozen=True)
class CollectResult:
    name: str
    effective_date: str
    article_count: int
    unit_count: int
    raw_path: Path


def pick_hit(spec: LawSpec, hits: list[SearchHit]) -> SearchHit:
    """검색은 부분 일치이므로 법령명이 정확히 같은 현행 건만 고른다."""
    exact = [h for h in hits if h.name == spec.name and h.status == "현행"]
    if not exact:
        names = ", ".join(h.name for h in hits[:5]) or "없음"
        raise CollectorError(f"'{spec.name}' 현행 정확 일치 결과가 없습니다 (검색 결과: {names})")
    return exact[0]


def parse_body(kind: str, xml_text: str) -> ParsedDoc:
    """본문 파싱. 파서 오류는 수집 실패로 바꿔, 한 법령의 실패가 나머지 수집을 막지 않게 한다."""
    try:
        return parse_law(xml_text) if kind == "law" else parse_admrul(xml_text)
    except ParseError as e:
        raise CollectorError(f"본문 파싱 실패: {e}") from e


def collect_one(
    spec: LawSpec,
    client: LawApiClient,
    store: Store,
    raw_dir: Path,
    now: datetime | None = None,
) -> CollectResult:
    """법령 한 건을 수집해 data/raw와 DB에 저장한다."""
    hit = pick_hit(spec, client.search(spec.kind, spec.name))
    xml_text = client.fetch_body(spec.kind, hit.version_id)
    doc = parse_body(spec.kind, xml_text)
    if not doc.units:
        raise CollectorError(f"'{spec.name}' 본문에서 조문을 찾지 못했습니다")

    out = raw_dir / spec.name / f"{doc.effective_date}.xml"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(xml_text, encoding="utf-8")

    key = "MST" if spec.kind == "law" else "ID"
    url = _DETAIL_URL.format(target=spec.kind, key=key, vid=hit.version_id)
    saved = store.save_version(
        doc,
        law_code=spec.code,
        law_kind=spec.kind,
        version_id=hit.version_id,
        source_url=url,
        collected_at=now,
    )
    return CollectResult(spec.name, doc.effective_date, doc.article_count, saved, out)
