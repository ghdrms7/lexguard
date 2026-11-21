import pytest

from lexguard.parser.common import (
    circled_to_int,
    normalize_item_no,
    normalize_paragraph_no,
    normalize_subitem_no,
    to_iso_date,
)


@pytest.mark.parametrize(
    "ch,expected", [("①", 1), ("⑩", 10), ("⑳", 20), ("㉑", 21), ("㊿", 50), ("1", None), ("", None)]
)
def test_circled_to_int(ch, expected):
    assert circled_to_int(ch) == expected


def test_normalize_numbers():
    assert normalize_paragraph_no("②") == "2"
    assert normalize_paragraph_no("3") == "3"
    assert normalize_paragraph_no("<16>") == "16"  # 원문자 범위를 넘는 항 (신용정보법 시행령)
    assert normalize_paragraph_no("(17)") == "17"
    assert normalize_paragraph_no("가") == ""
    assert normalize_item_no("1.") == "1"
    assert normalize_item_no("1의2.") == "1-2"
    assert normalize_subitem_no("가.") == "가"


def test_to_iso_date():
    assert to_iso_date("20260911") == "2026-09-11"
    assert to_iso_date("") == ""
