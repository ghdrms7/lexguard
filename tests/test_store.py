import pytest

from lexguard.parser.law import parse_law
from lexguard.store import Store


@pytest.fixture
def store():
    s = Store(":memory:")
    yield s
    s.close()


def save(store, doc, **overrides):
    kwargs = {"law_code": "PIPA", "law_kind": "law", "version_id": "1", "source_url": "u"}
    kwargs.update(overrides)
    return store.save_version(doc, **kwargs)


def test_save_and_count(store, law_body):
    doc = parse_law(law_body)
    assert save(store, doc) == len(doc.units)
    assert store.count_articles("PIPA") == doc.article_count == 5


def test_save_is_idempotent(store, law_body):
    doc = parse_law(law_body)
    save(store, doc)
    save(store, doc)
    total = store.conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
    assert total == len(doc.units)


def test_is_current_moves_to_latest_version(store, law_body):
    old = parse_law(law_body)
    old.effective_date = "2025-01-01"
    new = parse_law(law_body)
    save(store, old, version_id="old")
    save(store, new, version_id="new")
    versions = store.conn.execute(
        "SELECT effective_date, MAX(is_current) c FROM articles GROUP BY effective_date"
    ).fetchall()
    assert {r["effective_date"]: r["c"] for r in versions} == {
        "2025-01-01": 0,
        "2026-09-11": 1,
    }
    rows = store.get_article("개인정보 보호법", "29")
    assert {r["effective_date"] for r in rows} == {"2026-09-11"}


def test_get_article_keeps_document_order(store, law_body):
    save(store, parse_law(law_body))
    rows = store.get_article("개인정보 보호법", "7-2")
    assert [r["paragraph_no"] for r in rows][:3] == ["", "1", "2"]
    assert rows[0]["key"] == "PIPA:7-2:::"


def test_unknown_article_returns_empty(store, law_body):
    save(store, parse_law(law_body))
    assert store.get_article("개인정보 보호법", "999") == []


def test_fts_trigram_search(store, law_body):
    save(store, parse_law(law_body))
    hits = store.conn.execute(
        "SELECT a.key FROM articles_fts f JOIN articles a ON a.id = f.rowid "
        "WHERE articles_fts MATCH ?",
        ('"안전조치의무"',),
    ).fetchall()
    assert "PIPA:29:::" in {h["key"] for h in hits}
