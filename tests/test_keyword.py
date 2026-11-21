from lexguard.retriever.keyword import keyword_search
from tests.conftest import SAFE_NAME


def test_trigram_cannot_find_two_char_terms(loaded_store):
    """FTS5 trigram의 한계 확인: 2글자 질의는 0건. 그래서 LIKE 보조 경로가 필요하다."""
    n = loaded_store.conn.execute(
        "SELECT COUNT(*) FROM articles_fts WHERE articles_fts MATCH ?", ('"접속"',)
    ).fetchone()[0]
    assert n == 0


def test_two_char_token_found_via_like(loaded_store):
    rows = keyword_search(loaded_store, ["접속"], loaded_store.active_versions())
    assert rows
    assert all("접속" in r["text"] for r in rows)


def test_particle_variant_matches(loaded_store):
    # 질의 "접속기록은"으로도 원문 "접속기록을"이 잡힌다
    rows = keyword_search(loaded_store, ["접속기록은"], loaded_store.active_versions())
    assert any(r["key"] == "SAFE:8:1::" for r in rows)


def test_coverage_ranks_units_with_more_tokens_first(loaded_store):
    rows = keyword_search(loaded_store, ["접속기록을", "보관"], loaded_store.active_versions())
    top = rows[0]["text"]
    assert "접속기록" in top and "보관" in top


def test_scoped_to_active_versions_and_law_names(loaded_store):
    rows = keyword_search(loaded_store, ["접속기록"], {"PIPA": "2026-09-11"})
    assert {r["law_code"] for r in rows} <= {"PIPA"}
    rows = keyword_search(loaded_store, ["접속기록"], loaded_store.active_versions(), [SAFE_NAME])
    assert rows
    assert {r["law_name"] for r in rows} == {SAFE_NAME}


def test_empty_tokens_or_versions_return_nothing(loaded_store):
    assert keyword_search(loaded_store, [], loaded_store.active_versions()) == []
    assert keyword_search(loaded_store, ["접속기록"], {}) == []
