import pytest

from lexguard.retriever.embedder import HashEmbedder
from lexguard.service import LexGuardService, detect_unsupported_laws
from tests.conftest import ALIASES, SAFE_NAME

STORED = ["개인정보 보호법", SAFE_NAME]


@pytest.fixture
def service(loaded_store):
    return LexGuardService(loaded_store, ALIASES)


@pytest.mark.parametrize(
    "query,expected",
    [
        ("근로기준법 연차 일수는?", ["근로기준법"]),
        ("근로기준법의 연차휴가", ["근로기준법"]),
        ("개인정보 보호법 접속기록", []),
        ("개보법 제29조", []),
        ("개인정보보호법의 안전조치", []),
        ("접속기록 보관 방법은?", []),  # '방법'은 법령이 아니다
        ("불법적인 접근 차단", []),
        ("시행령 제30조", []),  # 저장된 법령명의 일부
        ("신용정보법 정의", ["신용정보법"]),
        ("민법과 근로기준법", ["민법", "근로기준법"]),
    ],
)
def test_detect_unsupported_laws(query, expected):
    assert detect_unsupported_laws(query, STORED, ALIASES) == expected


def test_alias_of_uncollected_law_is_unsupported():
    aliases = {**ALIASES, "신정법": "신용정보의 이용 및 보호에 관한 법률"}
    assert detect_unsupported_laws("신정법 정의", STORED, aliases) == ["신정법"]


def test_search_law_response_shape(service):
    r = service.search_law("개보법 제29조")
    assert set(r) >= {"query", "as_of", "semantic_ready", "evidence", "unsupported_laws",
                      "guidance", "results", "notice"}  # fmt: skip
    assert r["as_of"] == "현행"
    assert r["semantic_ready"] is False
    assert r["evidence"] == "ok"
    assert r["results"][0]["key"] == "PIPA:29:::"
    assert "법률 자문이 아닙니다" in r["notice"]


def test_search_law_flags_out_of_scope_question(service):
    r = service.search_law("근로기준법 연차휴가 일수")
    assert r["unsupported_laws"] == ["근로기준법"]
    assert any("확인 불가" in g for g in r["guidance"])


def test_search_law_empty_result_is_none_evidence(service):
    r = service.search_law("zzzzqqqq")
    assert r["results"] == []
    assert r["evidence"] == "none"
    assert any("not_found" in g for g in r["guidance"])


def test_search_law_semantic_only_is_weak(loaded_store):
    pytest.importorskip("sqlite_vec")
    from lexguard.retriever.semantic import SemanticIndex

    index = SemanticIndex(loaded_store, HashEmbedder())
    index.build()
    service = LexGuardService(loaded_store, ALIASES, lambda: index)
    r = service.search_law("연차 휴가")  # 키워드로는 걸리지 않는 질문
    assert r["semantic_ready"] is True
    assert r["results"]
    assert r["evidence"] == "weak"
    assert any("약한 근거" in g for g in r["guidance"])


def test_search_law_validates_arguments(service):
    assert service.search_law("접속기록", as_of="2026/01/01")["status"] == "error"
    assert len(service.search_law("개인정보", top_k=999)["results"]) <= 30
    assert len(service.search_law("개인정보", top_k=0)["results"]) <= 1


def test_get_article_found_with_alias(service):
    r = service.get_article("개보법", "29")
    assert r["status"] == "found"
    assert r["law_name"] == "개인정보 보호법"
    assert r["effective_date"] == "2026-09-11"
    assert r["units"][0]["key"] == "PIPA:29:::"
    assert r["units"][0]["level"] == "article"
    assert r["delegation"] == []
    assert "구축되지 않았" in r["delegation_note"]


def test_get_article_accepts_branch_notation_and_name_spacing(service):
    r = service.get_article("개인정보보호법", "제7조의2")
    assert r["status"] == "found"
    assert r["article_no"] == "7-2"
    assert [u["level"] for u in r["units"]][:3] == ["article", "paragraph", "paragraph"]


def test_get_article_single_paragraph(service):
    r = service.get_article(SAFE_NAME, "8", paragraph=1)
    keys = [u["key"] for u in r["units"]]
    assert "SAFE:8:1::" in keys
    assert "SAFE:8:2::" not in keys
    assert "SAFE:8:::" in keys  # 조 머리는 맥락용으로 포함


def test_get_article_not_found_cases(service):
    law = service.get_article("근로기준법", "1")
    assert law["status"] == "not_found"
    assert "개인정보 보호법" in law["available_laws"]
    assert service.get_article("개보법", "999")["status"] == "not_found"
    assert service.get_article("개보법", "29", paragraph=9)["status"] == "not_found"
    old = service.get_article("개보법", "29", as_of="2020-01-01")
    assert old["status"] == "not_found"
    assert "버전 없음" in old["reason"]


def test_get_article_bad_input(service):
    assert service.get_article("개보법", "스물아홉")["status"] == "error"
    assert service.get_article("개보법", "29", as_of="어제")["status"] == "error"


def test_verify_citations_passthrough(service):
    good = {
        "key": "SAFE:8:1::",
        "law_name": SAFE_NAME,
        "article": "제8조 제1항",
        "effective_date": "2026-07-01",
        "quote": "접속기록을 1년 이상 보관",
    }
    r = service.verify_citations([good, {**good, "quote": "접속기록을 9년 보관"}])
    assert (r["valid_count"], r["total"], r["status"]) == (1, 2, "answered")
    assert service.verify_citations("nope")["status"] == "error"
    assert service.verify_citations([good], as_of="내일")["status"] == "error"


def test_guidance_mentions_keyword_only_when_semantic_unavailable(service):
    r = service.search_law("개보법 제29조")
    assert r["semantic_ready"] is False
    assert any("키워드 검색 결과만" in g for g in r["guidance"])


# ---- 삭제된 조문 안내 (M7) -----------------------------------------------------------


def _store_with_deleted(code, name, head_text):
    from lexguard.parser.models import ParsedDoc, Unit
    from lexguard.store import Store

    store = Store(":memory:")
    doc = ParsedDoc("1", name, "2026-01-01", "2026-01-01", [Unit("22", "", "", "", "", head_text)])
    store.save_version(doc, law_code=code, law_kind="law", version_id="1", source_url="u")
    return store


def test_deleted_article_is_flagged_with_date_and_no_guessed_destination():
    from lexguard.service import LexGuardService

    store = _store_with_deleted("ICNA", "정보통신망법", "제22조 삭제 <2020.2.4>")
    r = LexGuardService(store, {}).get_article("정보통신망법", "22")
    assert r["status"] == "found" and r["deleted"]["deleted_on"] == "2020-02-04"
    memo = r["deleted"]["migration_memo"]
    assert "법령 원문 아님" in memo and "추정하지 말고" in memo
    assert (
        "제" not in memo.replace("제공", "").split("이관되었다")[1][:5]
    )  # 대응 조문 번호를 적지 않는다


def test_deleted_article_of_other_law_or_year_has_no_migration_memo():
    from lexguard.service import LexGuardService

    other = _store_with_deleted("PIPA", "개인정보 보호법", "제22조 삭제 <2020.2.4>")
    assert (
        "migration_memo"
        not in LexGuardService(other, {}).get_article("개인정보 보호법", "22")["deleted"]
    )
    older = _store_with_deleted("ICNA", "정보통신망법", "제22조 삭제 <2004.1.29>")
    assert (
        "migration_memo"
        not in LexGuardService(older, {}).get_article("정보통신망법", "22")["deleted"]
    )


def test_live_article_has_no_deleted_flag():
    from lexguard.service import LexGuardService

    store = _store_with_deleted("ICNA", "정보통신망법", "제22조(동의) 이용자의 동의를 받아야 한다.")
    assert "deleted" not in LexGuardService(store, {}).get_article("정보통신망법", "22")
