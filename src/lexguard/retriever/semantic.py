"""의미 검색: sqlite-vec 인덱스 구축·검색."""

import sqlite3
from collections.abc import Callable

from lexguard.retriever.embedder import Embedder
from lexguard.retriever.query import article_label
from lexguard.store import Store

VEC_CANDIDATES = 200  # KNN은 버전 필터 전에 가져오므로 넉넉히 받는다


def embed_text(row: sqlite3.Row) -> str:
    """임베딩 입력. 호·목은 '1. ...'처럼 맥락이 없어서 법령명과 조 제목을 앞에 붙인다."""
    if not (row["paragraph_no"] or row["item_no"] or row["subitem_no"]):
        return f"{row['law_name']} {row['text']}"
    label = article_label(row["article_no"])
    return f"{row['law_name']} {label}({row['article_title']}) {row['text']}"


def load_vec_extension(conn: sqlite3.Connection) -> None:
    import sqlite_vec

    conn.enable_load_extension(True)
    try:
        sqlite_vec.load(conn)
    finally:
        conn.enable_load_extension(False)


class SemanticIndex:
    def __init__(self, store: Store, embedder: Embedder):
        self.store = store
        self.embedder = embedder
        load_vec_extension(store.conn)
        store.conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")

    def _meta(self, key: str) -> str | None:
        row = self.store.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def _set_meta(self, key: str, value: str) -> None:
        self.store.conn.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, value))

    def is_built(self) -> bool:
        """현재 임베더로 만든 인덱스가 있는지."""
        return self._meta("embedding_model") == self.embedder.name

    def build(
        self, batch_size: int = 32, progress: Callable[[int, int], None] | None = None
    ) -> int:
        """아직 벡터가 없는 단위만 임베딩한다. 모델이 바뀌었으면 처음부터 다시 만든다."""
        import sqlite_vec

        conn = self.store.conn
        if self._meta("embedding_model") not in (None, self.embedder.name):
            conn.execute("DROP TABLE IF EXISTS articles_vec")
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'articles_vec'"
        ).fetchone()

        existing = (
            {r[0] for r in conn.execute("SELECT rowid FROM articles_vec")} if has_table else set()
        )
        current = {r["id"] for r in conn.execute("SELECT id FROM articles")}
        for stale in existing - current:  # 재수집으로 id가 바뀌어 남은 고아 벡터
            conn.execute("DELETE FROM articles_vec WHERE rowid = ?", (stale,))
        missing = sorted(current - existing)

        done = 0
        for start in range(0, len(missing), batch_size):
            ids = missing[start : start + batch_size]
            rows = conn.execute(
                f"SELECT * FROM articles WHERE id IN ({','.join('?' * len(ids))})", ids
            ).fetchall()
            vectors = self.embedder.embed([embed_text(r) for r in rows])
            if not has_table:
                dim = len(vectors[0])
                conn.execute(
                    f"CREATE VIRTUAL TABLE articles_vec USING vec0(embedding float[{dim}])"
                )
                has_table = True
            for row, vec in zip(rows, vectors, strict=True):
                conn.execute(
                    "INSERT INTO articles_vec (rowid, embedding) VALUES (?, ?)",
                    (row["id"], sqlite_vec.serialize_float32(vec)),
                )
            done += len(rows)
            if progress:
                progress(done, len(missing))
        self._set_meta("embedding_model", self.embedder.name)
        conn.commit()
        return done

    def search(
        self,
        query: str,
        versions: dict[str, str],
        law_names: list[str] | None = None,
        limit: int = 30,
    ) -> list[sqlite3.Row]:
        import sqlite_vec

        if not self.is_built():
            return []
        vec = sqlite_vec.serialize_float32(self.embedder.embed([query])[0])
        hits = self.store.conn.execute(
            "SELECT rowid, distance FROM articles_vec WHERE embedding MATCH ? AND k = ? "
            "ORDER BY distance",
            (vec, VEC_CANDIDATES),
        ).fetchall()
        out: list[sqlite3.Row] = []
        for hit in hits:
            row = self.store.conn.execute(
                "SELECT * FROM articles WHERE id = ?", (hit["rowid"],)
            ).fetchone()
            if row is None or versions.get(row["law_code"]) != row["effective_date"]:
                continue
            if law_names and row["law_name"] not in law_names:
                continue
            out.append(row)
            if len(out) >= limit:
                break
        return out
