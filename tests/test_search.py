import pytest

from lexguard.retriever.embedder import HashEmbedder
from lexguard.retriever.search import Retriever, article_label, rrf_merge
from tests.conftest import ALIASES, SAFE_NAME


def test_article_label():
    assert article_label("29") == "제29조"
    assert article_label("7-2") == "제7조의2"


def test_rrf_prefers_items_found_by_both_rankings():
    r1, r2, r3 = ({"id": i} for i in (1, 2, 3))
    merged = rrf_merge({"keyword": [r1, r2], "semantic": [r2, r3]})
    assert [row["id"] for row, _, _ in merged] == [2, 1, 3]
    assert merged[0][2] == ["keyword", "semantic"]


def test_reference_lookup_comes_first(loaded_store):
    results = Retriever(loaded_store, ALIASES).search("개보법 제29조")
    assert results[0].key == "PIPA:29:::"
    assert results[0].sources == ["ref"]
    assert results[0].article == "제29조"


def test_reference_lookup_excludes_items_and_handles_branch_article(loaded_store):
    keys = [r.key for r in Retriever(loaded_store, ALIASES).search("개보법 제7조의2", top_k=20)]
    assert keys[:5] == [
        "PIPA:7-2:::",
        "PIPA:7-2:1::",
        "PIPA:7-2:2::",
        "PIPA:7-2:3::",
        "PIPA:7-2:4::",
    ]


def test_keyword_search_finds_retention_article(loaded_store):
    results = Retriever(loaded_store, ALIASES).search("접속기록 보관", top_k=10)
    assert any(r.key.startswith("SAFE:8:") for r in results)


def test_alias_in_query_does_not_hide_implementing_notice(loaded_store):
    results = Retriever(loaded_store, ALIASES).search("개보법 접속기록 보관", top_k=10)
    assert any(r.law_name == SAFE_NAME for r in results)


def test_laws_filter_accepts_alias(loaded_store):
    results = Retriever(loaded_store, ALIASES).search("접속기록 보관", laws=["개보법"], top_k=10)
    assert results
    assert {r.law_name for r in results} == {"개인정보 보호법"}


def test_as_of_before_any_version_returns_nothing(loaded_store):
    assert Retriever(loaded_store, ALIASES).search("접속기록", as_of="2020-01-01") == []


def test_top_k_is_respected(loaded_store):
    assert len(Retriever(loaded_store, ALIASES).search("개인정보", top_k=3)) == 3


def test_no_match_returns_empty(loaded_store):
    assert Retriever(loaded_store, ALIASES).search("근로기준법 연차휴가 일수") == []


@pytest.fixture
def semantic(loaded_store):
    pytest.importorskip("sqlite_vec")
    from lexguard.retriever.semantic import SemanticIndex

    index = SemanticIndex(loaded_store, HashEmbedder())
    index.build()
    return index


def test_semantic_index_build_is_incremental(loaded_store, semantic):
    total = loaded_store.conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
    assert semantic.is_built()
    assert semantic.build() == 0
    vec = loaded_store.conn.execute("SELECT COUNT(*) FROM articles_vec").fetchone()[0]
    assert vec == total


def test_semantic_index_drops_stale_vectors_after_recollect(loaded_store, semantic, law_body):
    from lexguard.parser.law import parse_law

    # 재수집하면 articles.id가 모두 새로 매겨져 기존 벡터가 고아가 된다
    loaded_store.save_version(
        parse_law(law_body), law_code="PIPA", law_kind="law", version_id="1", source_url="u"
    )
    semantic.build()
    vec_ids = {r[0] for r in loaded_store.conn.execute("SELECT rowid FROM articles_vec")}
    assert vec_ids == {r[0] for r in loaded_store.conn.execute("SELECT id FROM articles")}


def test_hybrid_search_marks_semantic_source(loaded_store, semantic):
    results = Retriever(loaded_store, ALIASES, semantic).search("접속기록 보관 기간", top_k=8)
    assert any("semantic" in r.sources for r in results)
    assert any("keyword" in r.sources for r in results)


def test_semantic_respects_law_filter_and_versions(loaded_store, semantic):
    rows = semantic.search("접속기록 보관", loaded_store.active_versions(), ["개인정보 보호법"])
    assert rows
    assert {r["law_name"] for r in rows} == {"개인정보 보호법"}
    assert semantic.search("접속기록 보관", {}) == []


def test_embed_text_adds_context_to_short_units(loaded_store):
    from lexguard.retriever.semantic import embed_text

    q = "SELECT * FROM articles WHERE key = ?"
    item = loaded_store.conn.execute(q, ("SAFE:8:1:1:",)).fetchone()
    assert embed_text(item).startswith(f"{SAFE_NAME} 제8조(접속기록의 보관 및 점검) 1.")
    branch = loaded_store.conn.execute(q, ("PIPA:7-2:1::",)).fetchone()
    assert "제7조의2(" in embed_text(branch)
