import dataclasses

import pytest

from lexguard.parser.admrul import parse_admrul
from lexguard.parser.models import Unit
from lexguard.verifier.verify import normalize_ws, verify_citations
from tests.conftest import SAFE_NAME

GOOD = {
    "key": "SAFE:8:1::",
    "law_name": SAFE_NAME,
    "article": "제8조 제1항",
    "effective_date": "2026-07-01",
    "quote": "접속기록을 1년 이상 보관",
}


def check(store, **changes):
    citation = {**GOOD, **changes}
    report = verify_citations(store, [citation])
    return report.results[0]


def test_valid_citation(loaded_store):
    r = check(loaded_store)
    assert r.valid
    assert r.matched_key == "SAFE:8:1::"
    assert r.effective_date == "2026-07-01"


def test_quote_matches_after_whitespace_normalization(loaded_store):
    assert check(loaded_store, quote="접속기록을   1년\n이상  보관").valid


def test_nonexistent_key_is_invalid(loaded_store):
    r = check(loaded_store, key="SAFE:99:1::", article="")
    assert not r.valid
    assert "존재하지 않는 조문 키" in r.reason


def test_unknown_law_code_is_invalid(loaded_store):
    r = check(loaded_store, key="NOPE:1:::", article="")
    assert not r.valid
    assert "법령 코드" in r.reason


def test_malformed_key_is_invalid(loaded_store):
    r = check(loaded_store, key="SAFE:8")
    assert not r.valid
    assert "키 형식" in r.reason


def test_quote_not_in_text_is_invalid(loaded_store):
    r = check(loaded_store, quote="접속기록을 3년 이상 보관")
    assert not r.valid
    assert "원문에 없음" in r.reason


def test_empty_quote_is_invalid(loaded_store):
    assert not check(loaded_store, quote="  ").valid


def test_law_name_mismatch_is_invalid(loaded_store):
    r = check(loaded_store, law_name="개인정보 보호법")
    assert not r.valid
    assert "법령명 불일치" in r.reason


@pytest.mark.parametrize("label", ["제9조 제1항", "제8조 제2항", "제8조 제1항 제1호"])
def test_article_label_not_matching_key_is_invalid(loaded_store, label):
    r = check(loaded_store, article=label)
    assert not r.valid
    assert "표기" in r.reason


def test_less_specific_label_is_allowed(loaded_store):
    assert check(loaded_store, article="제8조").valid


def test_unparseable_label_is_invalid(loaded_store):
    assert not check(loaded_store, article="8조 1항").valid


def test_parent_key_with_quote_in_child_points_to_matched_key(loaded_store):
    r = check(loaded_store, key="SAFE:8:::", article="제8조")
    assert r.valid
    assert r.matched_key == "SAFE:8:1::"
    assert "하위" in r.reason


def test_quote_spanning_heading_and_paragraph(loaded_store):
    r = check(
        loaded_store,
        key="SAFE:8:::",
        article="제8조",
        quote="제8조(접속기록의 보관 및 점검) ① 개인정보처리자는",
    )
    assert r.valid
    assert r.matched_key == "SAFE:8:::"


def test_cited_effective_date_without_stored_version_is_mismatch(loaded_store):
    r = check(loaded_store, effective_date="2020-01-01")
    assert not r.valid
    assert "시행일 불일치" in r.reason


@pytest.fixture
def store_with_old_version(loaded_store, admrul_body):
    """현행(2026-07-01) 외에 구법(2025-01-01) 버전을 함께 저장한다. 구법에는 보관기간이 6개월."""
    old = parse_admrul(admrul_body)
    old.effective_date = "2025-01-01"
    old.units = [
        dataclasses.replace(u, text=u.text.replace("1년", "6개월"))
        if u.key("SAFE") == "SAFE:8:1::"
        else u
        for u in old.units
    ]
    old.units.append(
        Unit("99", "폐지된 조문", "", "", "", "제99조(폐지된 조문) 옛 규정", "2025-01-01")
    )
    loaded_store.save_version(
        old, law_code="SAFE", law_kind="admrul", version_id="old", source_url="u", is_current=False
    )
    return loaded_store


def test_citing_old_version_is_invalid(store_with_old_version):
    r = check(
        store_with_old_version, effective_date="2025-01-01", quote="접속기록을 6개월 이상 보관"
    )
    assert not r.valid
    assert "구법" in r.reason


def test_old_quote_without_cited_date_fails_against_current(store_with_old_version):
    assert not check(store_with_old_version, quote="접속기록을 6개월 이상 보관").valid


def test_key_existing_only_in_old_version_is_invalid(store_with_old_version):
    r = check(
        store_with_old_version, key="SAFE:99:::", article="", effective_date="", quote="옛 규정"
    )
    assert not r.valid
    assert "구법" in r.reason


def test_as_of_selects_old_version(store_with_old_version):
    old = {**GOOD, "effective_date": "2025-01-01", "quote": "접속기록을 6개월 이상 보관"}
    report = verify_citations(store_with_old_version, [old], as_of="2025-06-01")
    assert report.results[0].valid
    assert report.as_of == "2025-06-01"


def test_report_status_and_disclaimer(loaded_store):
    bad = {**GOOD, "key": "SAFE:99:1::", "article": ""}
    mixed = verify_citations(loaded_store, [GOOD, bad])
    assert mixed.status == "answered"
    assert (mixed.valid_count, mixed.all_valid) == (1, False)

    none_valid = verify_citations(loaded_store, [bad])
    assert none_valid.status == "not_found"

    empty = verify_citations(loaded_store, [])
    assert empty.status == "not_found"
    assert not empty.all_valid

    d = mixed.to_dict()
    assert d["total"] == 2
    assert "법률 자문이 아닙니다" in d["disclaimer"]


def test_normalize_ws():
    assert normalize_ws(" a \n\t b  c ") == "a b c"
