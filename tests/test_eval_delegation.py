import pytest

from lexguard.evaluation.dataset import Question
from lexguard.evaluation.delegation import (
    citation_phrase,
    covered,
    decree_code,
    delegated_units,
)
from lexguard.evaluation.sheet import build_sheet
from lexguard.parser.models import ParsedDoc, Unit
from lexguard.store import Store


def _doc(name: str, units: list[Unit]) -> ParsedDoc:
    return ParsedDoc(
        law_id=name, law_name=name, promulgation_date="2026-01-01",
        effective_date="2026-07-01", units=units,
    )  # fmt: skip


def _u(art, para="", item="", text=""):
    return Unit(art, "", para, item, "", text)


@pytest.fixture
def store(tmp_path):
    """가상 법(PIPA)과 시행령(PIPA-DEC): 위임 문구와 인용 관계만 갖춘 최소 데이터."""
    st = Store(tmp_path / "t.db")
    law = [
        _u("26", text="제26조(위탁)"),
        _u("26", "1", text="① 문서로 하여야 한다."),
        _u("26", "1", "1", "1. 목적 외 처리 금지"),
        _u("26", "1", "3", "3. 그 밖에 대통령령으로 정한 사항"),
        _u("26-2", "1", text="① 대통령령으로 정하는 바에 따른다."),
    ]
    dec = [
        _u("28", "1", text='① 법 제26조제1항제3호에서 "대통령령으로 정한 사항"이란 다음을 말한다.'),
        _u("28", "1", "1", "1. 위탁업무의 목적 및 범위"),
        _u("29", "1", text='① 법 제26조의2제1항에서 "대통령령으로 정하는 바"란 다음을 말한다.'),
        _u("30", "1", text="① 법 제26조제1항제3호와 무관한 말이 아니라 제30조 본문이다. 법 제26조제1항제30호"),
    ]
    st.save_version(_doc("개인정보 보호법", law), law_code="PIPA", law_kind="law",
                    version_id="1", source_url="u")  # fmt: skip
    st.save_version(_doc("개인정보 보호법 시행령", dec), law_code="PIPA-DEC", law_kind="decree",
                    version_id="2", source_url="u")  # fmt: skip
    return st


def test_citation_phrase():
    assert citation_phrase("PIPA:26:1:3:") == "법 제26조제1항제3호"
    assert citation_phrase("PIPA:28-4:3::") == "법 제28조의4제3항"
    assert citation_phrase("PIPA:28-8:1:3:나") == "법 제28조의8제1항제3호나목"
    assert citation_phrase("PIPA:30:::") == "법 제30조"
    assert citation_phrase("X:6:1:1-2:") == "법 제6조제1항제1호의2"


def test_decree_code_requires_collected_decree():
    assert decree_code("PIPA", {"PIPA": "d", "PIPA-DEC": "d"}) == "PIPA-DEC"
    assert decree_code("PIPA", {"PIPA": "d"}) is None


def test_finds_decree_article_for_delegating_item(store):
    versions = store.active_versions(None)
    # 항 키만 주어도 하위 호의 "대통령령으로 정한 사항"을 찾는다.
    assert delegated_units("PIPA:26:1::", store, versions) == [
        ("PIPA:26:1:3:", "PIPA-DEC:28:1::")
    ]


def test_branch_article_is_not_confused_with_base_article(store):
    versions = store.active_versions(None)
    # 제26조의2 위임은 제26조제1항제3호 인용(시행령 28조)과 섞이지 않는다.
    assert delegated_units("PIPA:26-2:1::", store, versions) == [
        ("PIPA:26-2:1::", "PIPA-DEC:29:1::")
    ]


def test_no_delegation_or_unknown_key(store):
    versions = store.active_versions(None)
    assert delegated_units("PIPA:26:1:1:", store, versions) == []
    assert delegated_units("NOPE:1:::", store, versions) == []
    assert delegated_units("bad-key", store, versions) == []


def test_covered():
    assert covered("PIPA-DEC:28:1::", ["PIPA-DEC:28:1::"])
    assert covered("PIPA-DEC:28:1::", ["PIPA-DEC:28:::"])  # 조 전체가 이미 근거
    assert not covered("PIPA-DEC:28:1::", ["PIPA-DEC:29:1::"])
    assert not covered("PIPA-DEC:28:1::", ["PIPA:26:1::"])


def test_sheet_shows_delegated_decree_and_phrase_source(store):
    q = Question(id="Q1", question="위탁 문서 사항?", scope="in", category="위탁",
                 expected_keys=["PIPA:26:1::"],
                 expected_answer_contains=["목적 외", "위탁업무의 목적 및 범위", "없는문구"])  # fmt: skip
    sheet = build_sheet([q], store, {}, "2026-11-14")
    assert "위임 시행령 조문" in sheet
    assert "**위임한 곳:** `PIPA:26:1:3:` (정답 근거에 추가할지 검토)" in sheet
    assert "위탁업무의 목적 및 범위" in sheet  # 시행령 호 본문까지 보인다
    assert "✔ 원문에 있음: 「목적 외」" in sheet
    assert "정답 근거에는 없고 위임 시행령에만 있음: 「위탁업무의 목적 및 범위」" in sheet
    assert "⚠ 원문에 없음: 「없는문구」" in sheet


def test_sheet_marks_decree_already_in_expected_keys(store):
    q = Question(id="Q1", question="?", scope="in", category="위탁",
                 expected_keys=["PIPA:26:1::", "PIPA-DEC:28:1::"],
                 expected_answer_contains=["위탁업무의 목적 및 범위"])  # fmt: skip
    sheet = build_sheet([q], store, {}, "2026-11-14")
    assert "위임 시행령 조문" not in sheet  # 이미 근거에 있으면 되풀이하지 않는다
    assert "✔ 원문에 있음: 「위탁업무의 목적 및 범위」" in sheet
