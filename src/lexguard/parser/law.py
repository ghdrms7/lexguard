"""법령(law) 본문 XML 파서. 조·항·호·목이 태그로 구조화되어 있다."""

import xml.etree.ElementTree as ET

from lexguard.parser.common import (
    normalize_item_no,
    normalize_paragraph_no,
    normalize_subitem_no,
    to_iso_date,
)
from lexguard.parser.models import ParsedDoc, ParseError, Unit


def _text(elem: ET.Element, tag: str) -> str:
    return (elem.findtext(tag) or "").strip()


def parse_law(xml_text: str) -> ParsedDoc:
    """법령 본문 XML을 조·항·호·목 단위 목록으로 분해한다."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as e:
        raise ParseError(f"법령 XML 파싱 실패: {e}") from e
    base = root.find("기본정보")
    articles = root.find("조문")
    if root.tag != "법령" or base is None or articles is None:
        raise ParseError("법령 본문 구조가 아닙니다 (법령/기본정보/조문 태그 없음)")

    doc = ParsedDoc(
        law_id=_text(base, "법령ID"),
        law_name=_text(base, "법령명_한글"),
        promulgation_date=to_iso_date(_text(base, "공포일자")),
        effective_date=to_iso_date(_text(base, "시행일자")),
    )
    seen: set[str] = set()
    for unit in articles.findall("조문단위"):
        if _text(unit, "조문여부") != "조문":  # '전문'(장·절 제목)은 제외
            continue
        for u in _parse_article(unit):
            key = u.key("")
            if key in seen:
                raise ParseError(f"중복된 조문 키: {key}")
            seen.add(key)
            doc.units.append(u)
    return doc


def _parse_article(unit: ET.Element) -> list[Unit]:
    no = _text(unit, "조문번호")
    branch = _text(unit, "조문가지번호")
    article_no = f"{no}-{branch}" if branch else no
    title = _text(unit, "조문제목")
    eff = to_iso_date(_text(unit, "조문시행일자"))

    def make(p: str = "", i: str = "", s: str = "", text: str = "") -> Unit:
        return Unit(article_no, title, p, i, s, text.strip(), eff)

    out = [make(text=_text(unit, "조문내용"))]
    for child in unit:
        if child.tag == "항":
            out.extend(_parse_paragraph(child, make))
        elif child.tag == "호":  # 항 없이 조 바로 아래에 호가 오는 경우
            out.extend(_parse_item(child, "", make))
    return out


def _parse_paragraph(para: ET.Element, make) -> list[Unit]:
    p = normalize_paragraph_no(_text(para, "항번호"))
    out = []
    content = _text(para, "항내용")
    if p or content:  # 번호·내용 없이 호만 담은 껍데기 항은 행을 만들지 않는다
        out.append(make(p=p, text=content))
    for item in para.findall("호"):
        out.extend(_parse_item(item, p, make))
    return out


def _parse_item(item: ET.Element, p: str, make) -> list[Unit]:
    i = normalize_item_no(_text(item, "호번호"))
    branch = _text(item, "호가지번호")  # '1의2호'는 호번호 '1.' + 호가지번호 '2'로 온다
    if branch:
        i = f"{i}-{branch}"
    out = [make(p=p, i=i, text=_text(item, "호내용"))]
    for sub in item.findall("목"):
        s = normalize_subitem_no(_text(sub, "목번호"))
        out.append(make(p=p, i=i, s=s, text=_text(sub, "목내용")))
    return out
