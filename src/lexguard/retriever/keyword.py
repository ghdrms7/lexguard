"""키워드 검색: FTS5 trigram + 2글자 토큰 LIKE 보조.

trigram 토크나이저는 3글자 미만 질의를 찾지 못하므로(예: "접속"), 2글자 토큰은
LIKE로 따로 찾는다. 후보 순위는 질의 토큰을 몇 개 포함하는지(커버리지)를 우선하고
BM25는 동점 처리에 쓴다.
"""

import sqlite3

from lexguard.retriever.query import token_variants
from lexguard.store import Store

CANDIDATE_LIMIT = 200


def _fts_expression(tokens: list[str]) -> str | None:
    """3글자 이상 변형을 OR로 묶은 FTS5 질의. 쓸 수 있는 토큰이 없으면 None."""
    terms: list[str] = []
    for token in tokens:
        for variant in token_variants(token):
            if len(variant) >= 3:
                terms.append('"' + variant.replace('"', '""') + '"')
    return " OR ".join(dict.fromkeys(terms)) or None


def _scope_clause(versions: dict[str, str], law_names: list[str] | None) -> tuple[str, list[str]]:
    """활성 버전(법령코드·시행일 쌍)과 법령명 제한을 SQL 조건으로 만든다."""
    if not versions:
        return "0", []
    pairs = ",".join("(?,?)" for _ in versions)
    args = [v for code, eff in versions.items() for v in (code, eff)]
    clause = f"(a.law_code, a.effective_date) IN (VALUES {pairs})"
    if law_names:
        clause += f" AND a.law_name IN ({','.join('?' for _ in law_names)})"
        args += law_names
    return clause, args


def keyword_search(
    store: Store,
    tokens: list[str],
    versions: dict[str, str],
    law_names: list[str] | None = None,
    limit: int = 30,
) -> list[sqlite3.Row]:
    """질의 토큰을 가장 많이 포함하는 순으로 조문 단위를 돌려준다."""
    if not tokens:
        return []
    scope, scope_args = _scope_clause(versions, law_names)
    candidates: dict[int, tuple[sqlite3.Row, float]] = {}

    fts = _fts_expression(tokens)
    if fts:
        rows = store.conn.execute(
            f"""SELECT a.*, bm25(articles_fts) AS rank FROM articles_fts
                JOIN articles a ON a.id = articles_fts.rowid
                WHERE articles_fts MATCH ? AND {scope}
                ORDER BY rank LIMIT {CANDIDATE_LIMIT}""",
            [fts, *scope_args],
        ).fetchall()
        for r in rows:
            candidates[r["id"]] = (r, r["rank"])

    for token in (t for t in tokens if len(t) == 2):
        rows = store.conn.execute(
            f"SELECT a.* FROM articles a WHERE a.text LIKE ? AND {scope} LIMIT {CANDIDATE_LIMIT}",
            [f"%{token}%", *scope_args],
        ).fetchall()
        for r in rows:
            candidates.setdefault(r["id"], (r, 0.0))

    def coverage(row: sqlite3.Row) -> int:
        text = row["text"]
        return sum(any(v in text for v in token_variants(t)) for t in tokens)

    # 커버리지 내림차순, 같으면 BM25(작을수록 좋음)
    ranked = sorted(candidates.values(), key=lambda c: (-coverage(c[0]), c[1], c[0]["id"]))
    return [row for row, _ in ranked[:limit]]
