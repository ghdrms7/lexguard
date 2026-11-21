"""과거·시행예정 버전 수집: 시행일 법령(eflaw) 목록에서 버전을 골라 시행일별로 저장한다.

행정규칙(admrul)은 시행일 이력 API가 없어 현행 버전만 가진다 (수집 시 건너뛴다).
"""

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from lexguard.collector.client import CollectorError, LawApiClient, SearchHit
from lexguard.collector.collect import _DETAIL_URL, collect_one, parse_body, pick_hit
from lexguard.config import LawSpec
from lexguard.store import Store

DEFAULT_KEEP = 3  # 현행 포함 최근 시행일 버전 수


@dataclass
class HistoryResult:
    name: str
    saved: list[str] = field(default_factory=list)  # 저장한 시행일(YYYY-MM-DD)
    upcoming: list[str] = field(default_factory=list)  # 그중 시행예정
    skipped_reason: str = ""


def iso(yyyymmdd: str) -> str:
    return f"{yyyymmdd[:4]}-{yyyymmdd[4:6]}-{yyyymmdd[6:]}"


def pick_versions(
    spec: LawSpec, hits: list[SearchHit], keep: int = DEFAULT_KEEP
) -> list[SearchHit]:
    """수집할 버전: 현행 + 직전 연혁(합쳐서 keep개) + 모든 시행예정. 시행일 오름차순.

    검색은 부분 일치라 법령명이 정확히 같은 건만 쓰고, 시행일이 같은 항목은 하나만 둔다.
    """
    by_date: dict[str, SearchHit] = {}
    for h in hits:
        if h.name == spec.name and h.effective_date and h.effective_date not in by_date:
            by_date[h.effective_date] = h
    current = [h for h in by_date.values() if h.status == "현행"]
    if not current:
        raise CollectorError(f"'{spec.name}' 현행 버전을 목록에서 찾지 못했습니다")
    upcoming = [h for h in by_date.values() if h.status == "시행예정"]
    past = sorted(
        (h for h in by_date.values() if h.status == "연혁"),
        key=lambda h: h.effective_date,
        reverse=True,
    )
    chosen = current + past[: max(keep - 1, 0)] + upcoming
    return sorted(chosen, key=lambda h: h.effective_date)


def collect_history(
    spec: LawSpec,
    client: LawApiClient,
    store: Store,
    raw_dir: Path,
    keep: int = DEFAULT_KEEP,
    now: datetime | None = None,
) -> HistoryResult:
    """법령 한 건의 과거·시행예정 버전을 모두 저장한다. 현행 버전만 is_current로 표시한다."""
    result = HistoryResult(spec.name)
    if spec.kind != "law":
        result.skipped_reason = "행정규칙은 시행일 이력 API가 없어 현행 버전만 보관"
        return result
    chosen = pick_versions(spec, client.search_versions(spec.name), keep)
    # 현행을 마지막에 저장해야 is_current 플래그가 현행에 남는다
    for hit in sorted(chosen, key=lambda h: h.status == "현행"):
        xml_text = client.fetch_body_at(hit.version_id, hit.effective_date)
        doc = parse_body("law", xml_text)
        if not doc.units:
            raise CollectorError(
                f"'{spec.name}' {hit.effective_date} 본문에서 조문을 찾지 못했습니다"
            )
        if doc.effective_date != iso(hit.effective_date):
            raise CollectorError(
                f"'{spec.name}' 요청 시행일 {hit.effective_date}와 본문 시행일 "
                f"{doc.effective_date}가 다릅니다"
            )
        out = raw_dir / spec.name / f"{doc.effective_date}.xml"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(xml_text, encoding="utf-8")
        url = _DETAIL_URL.format(target="eflaw", key="MST", vid=hit.version_id)
        store.save_version(
            doc,
            law_code=spec.code,
            law_kind=spec.kind,
            version_id=hit.version_id,
            source_url=f"{url}&efYd={hit.effective_date}",
            collected_at=now,
            is_current=hit.status == "현행",
        )
        result.saved.append(doc.effective_date)
        if hit.status == "시행예정":
            result.upcoming.append(doc.effective_date)
    result.saved.sort()
    return result


@dataclass
class RefreshResult:
    name: str
    changed: bool = False
    new_dates: list[str] = field(default_factory=list)  # 새로 저장한 시행일
    error: str = ""


def refresh_law(
    spec: LawSpec, client: LawApiClient, store: Store, raw_dir: Path, keep: int = DEFAULT_KEEP
) -> RefreshResult:
    """저장된 버전과 법제처의 현행·시행예정 버전을 비교해 달라졌으면 다시 수집한다."""
    stored_current = store.active_versions().get(spec.code)
    stored_dates = {
        r["effective_date"]
        for r in store.conn.execute(
            "SELECT DISTINCT effective_date FROM articles WHERE law_code = ?", (spec.code,)
        )
    }
    result = RefreshResult(spec.name)
    if spec.kind == "admrul":
        hit = pick_hit(spec, client.search("admrul", spec.name))
        if iso(hit.effective_date) != stored_current:
            r = collect_one(spec, client, store, raw_dir)
            result.changed, result.new_dates = True, [r.effective_date]
        return result
    hits = [h for h in client.search_versions(spec.name) if h.name == spec.name]
    live = {iso(h.effective_date): h for h in hits if h.status in ("현행", "시행예정")}
    live_current = next((iso(h.effective_date) for h in hits if h.status == "현행"), None)
    missing = sorted(set(live) - stored_dates)
    if missing or (live_current and live_current != stored_current):
        collect_history(spec, client, store, raw_dir, keep)
        result.changed, result.new_dates = True, missing
    return result
