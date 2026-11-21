"""조문 저장소: 버전별 저장, 현행 플래그, 조회."""

import sqlite3
from datetime import datetime
from pathlib import Path

from lexguard.parser.models import ParsedDoc
from lexguard.store.schema import SCHEMA


class Store:
    def __init__(self, path: Path | str, *, check_same_thread: bool = True):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=check_same_thread)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    def save_version(
        self,
        doc: ParsedDoc,
        *,
        law_code: str,
        law_kind: str,
        version_id: str,
        source_url: str,
        collected_at: datetime | None = None,
        is_current: bool = True,
    ) -> int:
        """한 법령의 한 시행일 버전을 저장한다. 같은 버전은 지우고 다시 쓴다(멱등)."""
        now = (collected_at or datetime.now()).isoformat(timespec="seconds")
        rows = [
            (
                u.key(law_code), law_code, doc.law_id, doc.law_name, law_kind, version_id,
                u.article_no, u.article_title, u.paragraph_no, u.item_no, u.subitem_no,
                u.text, doc.effective_date, doc.promulgation_date,
                u.article_effective_date, source_url, now,
            )
            for u in doc.units
        ]  # fmt: skip
        with self.conn:
            self.conn.execute(
                "DELETE FROM articles WHERE law_code = ? AND effective_date = ?",
                (law_code, doc.effective_date),
            )
            self.conn.executemany(
                """INSERT INTO articles (key, law_code, law_id, law_name, law_kind, version_id,
                    article_no, article_title, paragraph_no, item_no, subitem_no, text,
                    effective_date, promulgation_date, article_effective_date, source_url,
                    collected_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                rows,
            )
            if is_current:
                self.conn.execute(
                    "UPDATE articles SET is_current = 0 WHERE law_code = ?", (law_code,)
                )
                self.conn.execute(
                    "UPDATE articles SET is_current = 1 WHERE law_code = ? AND effective_date = ?",
                    (law_code, doc.effective_date),
                )
            self.conn.execute("INSERT INTO articles_fts (articles_fts) VALUES ('rebuild')")
        return len(rows)

    def count_articles(self, law_code: str, *, current_only: bool = True) -> int:
        """조(article) 단위 개수."""
        sql = "SELECT COUNT(DISTINCT article_no) FROM articles WHERE law_code = ?"
        if current_only:
            sql += " AND is_current = 1"
        return self.conn.execute(sql, (law_code,)).fetchone()[0]

    def active_versions(self, as_of: str | None = None) -> dict[str, str]:
        """법령코드 → 적용할 시행일. as_of가 없으면 현행, 있으면 그 날짜 이하 중 최신 버전."""
        if as_of is None:
            rows = self.conn.execute(
                "SELECT law_code, effective_date FROM articles WHERE is_current = 1 "
                "GROUP BY law_code"
            )
        else:
            rows = self.conn.execute(
                "SELECT law_code, MAX(effective_date) AS effective_date FROM articles "
                "WHERE effective_date <= ? GROUP BY law_code",
                (as_of,),
            )
        return {r["law_code"]: r["effective_date"] for r in rows}

    def law_names(self) -> dict[str, str]:
        """저장된 법령코드 → 법령명."""
        rows = self.conn.execute("SELECT DISTINCT law_code, law_name FROM articles")
        return {r["law_code"]: r["law_name"] for r in rows}

    def get_unit(self, key: str, effective_date: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM articles WHERE key = ? AND effective_date = ?", (key, effective_date)
        ).fetchone()

    def key_exists(self, key: str) -> bool:
        """어느 버전에든 해당 키가 있는지."""
        return (
            self.conn.execute("SELECT 1 FROM articles WHERE key = ?", (key,)).fetchone() is not None
        )

    def get_descendants(self, key: str, effective_date: str) -> list[sqlite3.Row]:
        """키 자신과 그 하위 단위(조 > 항 > 호 > 목)를 문서 순서로 돌려준다."""
        parts = key.split(":")
        if len(parts) != 5:
            return []
        code, article_no, *levels = parts
        # 가장 깊게 지정된 계층까지는 값이 정확히 같아야 하고, 그보다 깊은 계층은 제한하지 않는다
        deepest = max((i for i, v in enumerate(levels) if v), default=-1)
        columns = ("paragraph_no", "item_no", "subitem_no")
        sql = "SELECT * FROM articles WHERE law_code = ? AND effective_date = ? AND article_no = ?"
        args: list[str] = [code, effective_date, article_no]
        for i in range(deepest + 1):
            sql += f" AND {columns[i]} = ?"
            args.append(levels[i])
        return self.conn.execute(sql + " ORDER BY id", args).fetchall()

    def get_article_version(
        self, law_code: str, article_no: str, effective_date: str
    ) -> list[sqlite3.Row]:
        """특정 버전의 조 전체(조·항·호·목)를 문서 순서로."""
        return self.conn.execute(
            "SELECT * FROM articles WHERE law_code = ? AND effective_date = ? "
            "AND article_no = ? ORDER BY id",
            (law_code, effective_date, article_no),
        ).fetchall()

    def get_article(self, law_name: str, article_no: str) -> list[sqlite3.Row]:
        """현행 조문의 조·항·호·목 행을 문서 순서대로 돌려준다."""
        return self.conn.execute(
            """SELECT * FROM articles
               WHERE law_name = ? AND article_no = ? AND is_current = 1 ORDER BY id""",
            (law_name, article_no),
        ).fetchall()
