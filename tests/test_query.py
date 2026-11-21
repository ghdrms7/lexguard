from lexguard.retriever.query import ArticleRef, parse_query, rewrite_aliases, token_variants
from tests.conftest import ALIASES

NAMES = ["개인정보 보호법", "개인정보 보호법 시행령", "개인정보의 안전성 확보조치 기준"]


def test_rewrite_aliases_prefers_longest_alias():
    assert rewrite_aliases("개보법 시행령 제30조", ALIASES) == "개인정보 보호법 시행령 제30조"
    assert rewrite_aliases("개보법 제29조", ALIASES) == "개인정보 보호법 제29조"


def test_article_ref_is_bound_to_nearest_preceding_law():
    p = parse_query("개보법 시행령 제30조", ALIASES, NAMES)
    assert p.refs == [ArticleRef("개인정보 보호법 시행령", "30")]


def test_branch_article_ref():
    p = parse_query("개보법 제7조의2 알려줘", ALIASES, NAMES)
    assert p.refs == [ArticleRef("개인정보 보호법", "7-2")]


def test_multiple_refs_bind_to_their_own_law():
    p = parse_query("개보법 제29조와 안전성 확보조치 기준 제8조", ALIASES, NAMES)
    assert p.refs == [
        ArticleRef("개인정보 보호법", "29"),
        ArticleRef("개인정보의 안전성 확보조치 기준", "8"),
    ]


def test_ref_without_law_is_not_a_ref_and_not_a_token():
    p = parse_query("제29조 접속기록", ALIASES, NAMES)
    assert p.refs == []
    assert p.tokens == ["접속기록"]


def test_tokens_drop_law_names_refs_and_stopwords():
    p = parse_query("개보법 제29조 접속기록은 얼마나 보관해야 해?", ALIASES, NAMES)
    assert p.tokens == ["접속기록은", "보관해야"]


def test_token_variants_strip_particles():
    assert token_variants("접속기록은") == ["접속기록은", "접속기록", "접속기"]
    assert token_variants("보관") == ["보관"]
