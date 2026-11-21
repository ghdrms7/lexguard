import pytest

from lexguard.parser.law import parse_law
from lexguard.parser.models import ParseError


@pytest.fixture
def doc(law_body):
    return parse_law(law_body)


def by_key(doc, key):
    matches = [u for u in doc.units if u.key("PIPA") == key]
    assert len(matches) == 1, key
    return matches[0]


def test_metadata(doc):
    assert doc.law_id == "011357"
    assert doc.law_name == "개인정보 보호법"
    assert doc.promulgation_date == "2026-03-10"
    assert doc.effective_date == "2026-09-11"


def test_article_count_excludes_chapter_headings(doc):
    # 제2조, 제7조의2, 제8조, 제29조, 제30조 (장 제목 '전문'은 조가 아님)
    assert doc.article_count == 5
    assert not any(u.text.startswith("제4장") for u in doc.units)


def test_article_without_paragraph(doc):
    u = by_key(doc, "PIPA:29:::")
    assert u.level == "article"
    assert u.article_title == "안전조치의무"
    assert u.text.startswith("제29조(안전조치의무)")
    assert not any(x.article_no == "29" and x.paragraph_no for x in doc.units)


def test_deleted_article(doc):
    u = by_key(doc, "PIPA:8:::")
    assert "삭제" in u.text
    assert [x for x in doc.units if x.article_no == "8"] == [u]


def test_branch_article_with_paragraphs_and_items(doc):
    assert by_key(doc, "PIPA:7-2:1::").text.startswith("① 보호위원회는")
    assert by_key(doc, "PIPA:7-2:2:1:").text.startswith("1. 개인정보 보호 업무")
    assert by_key(doc, "PIPA:7-2:::").text == "제7조의2(보호위원회의 구성 등)"


def test_items_without_paragraph_number_and_subitems(doc):
    # 제2조는 번호 없는 껍데기 항 안에 호가 들어 있다 → 항 번호는 빈 문자열
    assert by_key(doc, "PIPA:2::1:").text.startswith('1. "개인정보"')
    assert by_key(doc, "PIPA:2::1:가").level == "subitem"
    assert by_key(doc, "PIPA:2::1:가").text.startswith("가. 성명")


def test_item_branch_number_from_branch_tag(doc):
    # 호번호 '1.' + 호가지번호 '2' → '1-2' (키 중복 방지)
    assert by_key(doc, "PIPA:2::1-2:").text.startswith("1의2.")


def test_article_effective_date_kept(doc):
    assert by_key(doc, "PIPA:29:::").article_effective_date == "2026-09-11"


def test_invalid_structure_raises():
    with pytest.raises(ParseError):
        parse_law("<AdmRulService/>")
    with pytest.raises(ParseError):
        parse_law("not xml")


def test_paragraph_numbers_beyond_circled_digits_are_not_collapsed_into_the_article():
    """⑮ 다음 항이 `<16>`으로 오는 법령(신용정보법 시행령 제2조): 조 키와 겹치면 안 된다."""
    xml = """<?xml version="1.0" encoding="UTF-8"?><법령><기본정보><법령ID>1</법령ID>
<공포일자>20260101</공포일자><법령명_한글>가상령</법령명_한글><시행일자>20260101</시행일자></기본정보>
<조문><조문단위><조문번호>2</조문번호><조문여부>조문</조문여부><조문제목>정의</조문제목>
<조문내용>제2조(정의)</조문내용>
<항><항번호>⑮</항번호><항내용>⑮ 열다섯째</항내용></항>
<항><항번호>&lt;16&gt;</항번호><항내용>&lt;16&gt; 열여섯째</항내용></항>
</조문단위></조문></법령>"""
    keys = [u.key("X") for u in parse_law(xml).units]
    assert keys == ["X:2:::", "X:2:15::", "X:2:16::"]
