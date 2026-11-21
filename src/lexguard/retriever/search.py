"""하이브리드 검색: 조문 직접 조회 + 키워드 + 의미 검색을 RRF로 결합한다."""

import sqlite3
from dataclasses import asdict, dataclass

from lexguard.retriever.keyword import keyword_search
from lexguard.retriever.query import article_label, parse_query
from lexguard.retriever.semantic import SemanticIndex
from lexguard.store import Store

RRF_K = 60


@dataclass
class SearchResult:
    key: str
    law_name: str
    article: str  # 예: "제7조의2"
    article_title: str
    text: str
    effective_date: str
    score: float
    sources: list[str]  # ref | keyword | semantic

    def to_dict(self) -> dict:
        return asdict(self)


def rrf_merge(
    rankings: dict[str, list[sqlite3.Row]], k: int = RRF_K
) -> list[tuple[sqlite3.Row, float, list[str]]]:
    """순위 목록들을 Reciprocal Rank Fusion으로 합친다. (행, 점수, 출처) 내림차순."""
    scores: dict[int, float] = {}
    rows: dict[int, sqlite3.Row] = {}
    sources: dict[int, list[str]] = {}
    for source, ranked in rankings.items():
        for rank, row in enumerate(ranked, start=1):
            scores[row["id"]] = scores.get(row["id"], 0.0) + 1.0 / (k + rank)
            rows[row["id"]] = row
            sources.setdefault(row["id"], []).append(source)
    order = sorted(scores, key=lambda i: (-scores[i], i))
    return [(rows[i], scores[i], sources[i]) for i in order]


class Retriever:
    def __init__(
        self,
        store: Store,
        aliases: dict[str, str],
        semantic: SemanticIndex | None = None,
    ):
        self.store = store
        self.aliases = aliases
        self.semantic = semantic

    def _to_result(self, row: sqlite3.Row, score: float, sources: list[str]) -> SearchResult:
        return SearchResult(
            key=row["key"],
            law_name=row["law_name"],
            article=article_label(row["article_no"]),
            article_title=row["article_title"],
            text=row["text"],
            effective_date=row["effective_date"],
            score=round(score, 6),
            sources=sources,
        )

    def _ref_rows(
        self, refs, versions: dict[str, str], law_names: list[str] | None
    ) -> list[sqlite3.Row]:
        """'개인정보 보호법 제29조'처럼 지정된 조의 조·항 단위(호·목 제외)."""
        out: list[sqlite3.Row] = []
        for ref in refs:
            if law_names and ref.law_name not in law_names:
                continue
            rows = self.store.conn.execute(
                "SELECT * FROM articles WHERE law_name = ? AND article_no = ? "
                "AND item_no = '' AND subitem_no = '' ORDER BY id",
                (ref.law_name, ref.article_no),
            ).fetchall()
            out += [r for r in rows if versions.get(r["law_code"]) == r["effective_date"]]
        return out

    def search(
        self,
        query: str,
        laws: list[str] | None = None,
        as_of: str | None = None,
        top_k: int = 8,
    ) -> list[SearchResult]:
        versions = self.store.active_versions(as_of)
        names = list(self.store.law_names().values())
        law_filter = [self.aliases.get(n, n) for n in laws] if laws else None
        parsed = parse_query(query, self.aliases, names)

        ref_rows = self._ref_rows(parsed.refs, versions, law_filter)
        rankings = {
            "keyword": keyword_search(self.store, parsed.tokens, versions, law_filter),
        }
        if self.semantic is not None:
            rankings["semantic"] = self.semantic.search(parsed.rewritten, versions, law_filter)

        results: list[SearchResult] = []
        seen: set[int] = set()
        for row in ref_rows:
            if len(results) < top_k:
                results.append(self._to_result(row, 1.0, ["ref"]))
                seen.add(row["id"])
        for row, score, sources in rrf_merge(rankings):
            if len(results) >= top_k:
                break
            if row["id"] not in seen:
                results.append(self._to_result(row, score, sources))
                seen.add(row["id"])
        return results
