"""파서 공용 유틸: 번호 정규화, 날짜 변환."""

import re

_CIRCLED_RANGES = ((0x2460, 1), (0x3251, 21), (0x32B1, 36))  # ①~⑳, ㉑~㉟, ㊱~㊿
_CIRCLED_LENGTH = {0x2460: 20, 0x3251: 15, 0x32B1: 15}


def circled_to_int(ch: str) -> int | None:
    """원문자(①)를 정수로 변환한다. 원문자가 아니면 None."""
    if not ch:
        return None
    code = ord(ch[0])
    for start, first in _CIRCLED_RANGES:
        if start <= code < start + _CIRCLED_LENGTH[start]:
            return first + code - start
    return None


def normalize_paragraph_no(raw: str) -> str:
    """항 번호를 정수 문자열로. '①' → '1', '2' → '2', '<16>'·'(16)' → '16'.

    ⑮ 다음 항은 원문 표기가 원문자가 아닌 `<16>` 꼴로 오는 법령이 있다(신용정보법 시행령 제2조).
    """
    raw = raw.strip()
    n = circled_to_int(raw)
    if n is not None:
        return str(n)
    digits = re.match(r"[<(\[]?\s*(\d+)", raw)
    return digits.group(1) if digits else ""


def normalize_item_no(raw: str) -> str:
    """호 번호 정규화. '1.' → '1', '1의2.' → '1-2'."""
    m = re.match(r"\s*(\d+)(?:의(\d+))?", raw)
    if not m:
        return ""
    return f"{m.group(1)}-{m.group(2)}" if m.group(2) else m.group(1)


def normalize_subitem_no(raw: str) -> str:
    """목 번호 정규화. '가.' → '가'."""
    return raw.strip().rstrip(".").strip()


def to_iso_date(raw: str | None) -> str:
    """YYYYMMDD → YYYY-MM-DD. 형식이 다르면 원본을 그대로 돌려준다."""
    raw = (raw or "").strip()
    if re.fullmatch(r"\d{8}", raw):
        return f"{raw[:4]}-{raw[4:6]}-{raw[6:]}"
    return raw
