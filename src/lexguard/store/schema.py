"""SQLite 스키마: 조문 테이블, 위임 관계 테이블, FTS5(trigram) 인덱스."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL,
    law_code TEXT NOT NULL,
    law_id TEXT NOT NULL,
    law_name TEXT NOT NULL,
    law_kind TEXT NOT NULL,
    version_id TEXT NOT NULL,
    article_no TEXT NOT NULL,
    article_title TEXT NOT NULL,
    paragraph_no TEXT NOT NULL,
    item_no TEXT NOT NULL,
    subitem_no TEXT NOT NULL,
    text TEXT NOT NULL,
    effective_date TEXT NOT NULL,
    promulgation_date TEXT NOT NULL,
    article_effective_date TEXT NOT NULL,
    source_url TEXT NOT NULL,
    collected_at TEXT NOT NULL,
    is_current INTEGER NOT NULL DEFAULT 0,
    UNIQUE (key, effective_date)
);
CREATE INDEX IF NOT EXISTS idx_articles_law ON articles (law_code, article_no);

CREATE TABLE IF NOT EXISTS delegation (
    from_key TEXT NOT NULL,
    to_key TEXT NOT NULL,
    PRIMARY KEY (from_key, to_key)
);

CREATE VIRTUAL TABLE IF NOT EXISTS articles_fts USING fts5(
    text, content='articles', content_rowid='id', tokenize='trigram'
);
"""
