"""행정규칙(admrul) 본문 XML 파서.

고시는 조문이 평문 `<조문내용>`으로만 제공되어 항(①)·호(1.)·목(가.)을
텍스트 패턴으로 분해한다. 장 제목(`제2장 ...`)은 건너뛴다.
"""

import re
import xml.etree.ElementTree as ET

from lexguard.parser.common import (
    circled_to_int,
    normalize_item_no,
    normalize_subitem_no,
    to_iso_date,
)
from lexguard.parser.models import ParsedDoc, ParseError, Unit

_ARTICLE_HEAD = re.compile(r"제(\d+)조(?:의(\d+))?")
_CHAPTER_HEAD = re.compile(r"제\d+[장절관]\s")
_ITEM_LINE = re.compile(r"^(\d+(?:의\d+)?)\.\s")
_SUBITEM_LINE = re.compile(r"^([가-힣])\.\s")


def _text(elem: ET.Element, tag: str) -> str:
    return (elem.findtext(tag) or "").strip()


def parse_admrul(xml_text: str) -> ParsedDoc:
    """행정규칙 본문 XML을 조·항·호·목 단위 목록으로 분해한다."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as e:
        raise ParseError(f"행정규칙 XML 파싱 실패: {e}") from e
    base = root.find("행정규칙기본정보")
    if root.tag != "AdmRulService" or base is None:
        raise ParseError("행정규칙 본문 구조가 아닙니다 (AdmRulService/행정규칙기본정보 태그 없음)")

    doc = ParsedDoc(
        law_id=_text(base, "행정규칙ID"),
        law_name=_text(base, "행정규칙명"),
        promulgation_date=to_iso_date(_text(base, "발령일자")),
        effective_date=to_iso_date(_text(base, "시행일자")),
    )
    seen: set[str] = set()
    for node in root.findall("조문내용"):
        text = (node.text or "").strip()
        if not text or _CHAPTER_HEAD.match(text + " "):
            continue
        for u in parse_article_text(text, doc.effective_date):
            key = u.key("")
            if key in seen:
                raise ParseError(f"중복된 조문 키: {key}")
            seen.add(key)
            doc.units.append(u)
    return doc


def _split_header(text: str) -> tuple[str, str, str, str]:
    """조문 머리를 (조번호, 제목, 머리 문자열, 나머지 본문)으로 나눈다."""
    m = _ARTICLE_HEAD.match(text)
    if not m:
        raise ParseError(f"조문 머리를 인식할 수 없습니다: {text[:40]!r}")
    article_no = f"{m.group(1)}-{m.group(2)}" if m.group(2) else m.group(1)
    pos = m.end()
    title = ""
    if text[pos : pos + 1] == "(":  # 제목 괄호는 중첩될 수 있어 깊이를 센다
        depth = 0
        for i in range(pos, len(text)):
            depth += (text[i] == "(") - (text[i] == ")")
            if depth == 0:
                title = text[pos + 1 : i]
                pos = i + 1
                break
    return article_no, title, text[: m.end()] + (f"({title})" if title else ""), text[pos:]


def parse_article_text(text: str, effective_date: str = "") -> list[Unit]:
    """조문 한 건의 평문을 조·항·호·목 단위로 분해한다."""
    article_no, title, head, rest = _split_header(text)
    lines = [ln.strip() for ln in rest.split("\n")]
    # 머리 바로 뒤에 이어지는 본문(첫 줄)은 머리와 같은 줄에 있다
    buckets: list[dict] = [{"p": "", "i": "", "s": "", "lines": [head]}]
    cur_p = cur_i = ""
    for ln in lines:
        if not ln:
            continue
        circled = circled_to_int(ln[0])
        item = _ITEM_LINE.match(ln)
        sub = _SUBITEM_LINE.match(ln)
        if circled is not None:
            cur_p, cur_i = str(circled), ""
            buckets.append({"p": cur_p, "i": "", "s": "", "lines": [ln]})
        elif item:
            cur_i = normalize_item_no(item.group(1))
            buckets.append({"p": cur_p, "i": cur_i, "s": "", "lines": [ln]})
        elif sub:
            s = normalize_subitem_no(sub.group(1))
            buckets.append({"p": cur_p, "i": cur_i, "s": s, "lines": [ln]})
        else:  # 표식 없는 줄은 직전 단위의 이어지는 문장
            buckets[-1]["lines"].append(ln)

    units = []
    for idx, b in enumerate(buckets):
        sep = " " if idx == 0 else "\n"  # 조 본문은 머리와 한 줄로 잇는다
        body = sep.join(b["lines"]).strip()
        units.append(Unit(article_no, title, b["p"], b["i"], b["s"], body, effective_date))
    return units
