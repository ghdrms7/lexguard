import pytest

from lexguard.parser.admrul import parse_admrul, parse_article_text
from lexguard.parser.models import ParseError


@pytest.fixture
def doc(admrul_body):
    return parse_admrul(admrul_body)


def get(doc, key):
    matches = [u for u in doc.units if u.key("SAFE") == key]
    assert len(matches) == 1, key
    return matches[0]


def test_metadata(doc):
    assert doc.law_id == "73493"
    assert doc.law_name == "개인정보의 안전성 확보조치 기준"
    assert doc.promulgation_date == "2026-07-01"
    assert doc.effective_date == "2026-07-01"


def test_chapter_headings_skipped(doc):
    # 제1조, 제6조, 제6조의2, 제8조
    assert doc.article_count == 4
    assert not any("장 총칙" in u.text for u in doc.units)


def test_article_without_paragraph(doc):
    u = get(doc, "SAFE:1:::")
    assert u.article_title == "목적"
    assert u.text.startswith("제1조(목적) 이 기준은")


def test_paragraphs_and_items(doc):
    assert get(doc, "SAFE:6:::").text == "제6조(접근통제)"
    assert get(doc, "SAFE:6:1::").text.startswith("① 개인정보처리자는 정보통신망을")
    assert get(doc, "SAFE:6:1:2:").text.startswith("2. 개인정보처리시스템에 접속한")
    assert get(doc, "SAFE:6:6::").text == "⑥ 삭제"


def test_branch_article(doc):
    u = get(doc, "SAFE:6-2:::")
    assert u.article_title == "인터넷망의 차단 조치 등"
    assert get(doc, "SAFE:6-2:2:1:").text.startswith("1. 위험 분석 결과")


def test_retention_period_citation_target(doc):
    # PRD 평가셋 예시(SAFE:8:1:)의 근거 문장이 해당 키에 있어야 한다
    assert "1년 이상 보관" in get(doc, "SAFE:8:1::").text


def test_nested_parentheses_in_title():
    units = parse_article_text("제3조(가(나)다) 본문이다.")
    assert units[0].article_title == "가(나)다"
    assert units[0].text == "제3조(가(나)다) 본문이다."


def test_subitems_and_continuation_lines():
    text = (
        "제5조(예시) ① 다음 각 호를 따른다.\n"
        "  1. 첫째 호\n"
        "  이어지는 문장\n"
        "    가. 첫째 목\n"
        "    나. 둘째 목\n"
        "  2. 둘째 호\n"
        "② 두 번째 항이다."
    )
    keys = {u.key("X"): u.text for u in parse_article_text(text)}
    assert keys["X:5:1:1:"] == "1. 첫째 호\n이어지는 문장"
    assert keys["X:5:1:1:가"] == "가. 첫째 목"
    assert keys["X:5:1:1:나"] == "나. 둘째 목"
    assert keys["X:5:1:2:"] == "2. 둘째 호"
    assert keys["X:5:2::"] == "② 두 번째 항이다."


def test_items_directly_under_article():
    units = parse_article_text("제2조(정의) 용어의 뜻은 다음과 같다.\n  1. 가\n  1의2. 나")
    assert [u.key("X") for u in units] == ["X:2:::", "X:2::1:", "X:2::1-2:"]
    assert units[0].text == "제2조(정의) 용어의 뜻은 다음과 같다."


def test_invalid_structure_raises():
    with pytest.raises(ParseError):
        parse_admrul("<법령/>")
    with pytest.raises(ParseError):
        parse_article_text("총칙 본문")
