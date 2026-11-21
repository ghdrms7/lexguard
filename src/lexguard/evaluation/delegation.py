"""위임 조문 자동 연결. 법 조문의 "대통령령으로 정하는 …"이 가리키는 시행령 조문을 찾는다.

시행령은 위임한 법 조문을 "법 제26조제1항제3호에서 …"처럼 본문에 적는다. 이 인용 문구를
DB 본문에서 찾아 연결하므로, 결과는 법제처 API 본문에서만 나온다 (추정 없음).
"""

import re

from lexguard.store import Store

DELEGATION_MARK = "대통령령"
_APPLY_PATTERN = re.compile(r"\s?(?:전단|후단|단서)?(?:에 따라|에 따른|에서|에도)")
MAX_DELEGATIONS = 8  # 문항 하나에 붙일 시행령 조문 상한 (시트가 지나치게 길어지는 것을 막는다)


def _branch(no: str, unit: str) -> str:
    """'28-4' → '28조의4'처럼 가지번호를 법령 표기로 바꾼다. unit은 조/호."""
    base, _, sub = no.partition("-")
    return f"{base}{unit}" + (f"의{sub}" if sub else "")


def citation_phrase(key: str) -> str:
    """위임한 법 단위의 키를 시행령이 쓰는 인용 문구로 바꾼다. 'PIPA:26:1:3:' → '법 제26조제1항제3호'."""
    _, article, para, item, sub = key.split(":")
    text = "법 제" + _branch(article, "조")
    if para:
        text += f"제{para}항"
    if item:
        text += "제" + _branch(item, "호")
    if sub:
        text += f"{sub}목"
    return text


def decree_code(law_code: str, versions: dict[str, str]) -> str | None:
    """법 코드에 대응하는 시행령 코드 ('PIPA' → 'PIPA-DEC'). 수집돼 있지 않으면 None."""
    code = f"{law_code}-DEC"
    return code if code in versions else None


def _unit_key(row) -> str:
    return ":".join(
        [row["law_code"], row["article_no"], row["paragraph_no"] or "", "", ""]
    )


def delegated_units(key: str, store: Store, versions: dict[str, str]) -> list[tuple[str, str]]:
    """key(와 그 하위 단위)가 위임한 시행령 조문을 찾는다.

    반환: [(위임한 법 단위 키, 시행령 항 단위 키)]. 시행령 항 단위는 인용이 발견된 항(없으면 조)이다.
    """
    parts = key.split(":")
    if len(parts) != 5 or parts[0] not in versions:
        return []
    dec = decree_code(parts[0], versions)
    if dec is None:
        return []
    found: list[tuple[str, str]] = []
    for row in store.get_descendants(key, versions[parts[0]]):
        if DELEGATION_MARK not in row["text"]:
            continue
        src_key = row["key"]
        phrase = citation_phrase(src_key)
        # 뒤에 숫자나 '의N'이 이어지면 다른 조항이므로 제외한다 ('제6조'와 '제6조의2' 구분).
        pattern = re.compile(re.escape(phrase) + r"(?!\d|의\d)")
        hits = store.conn.execute(
            "SELECT * FROM articles WHERE law_code = ? AND effective_date = ? AND text LIKE ? "
            "ORDER BY id",
            (dec, versions[dec], f"%{phrase}%"),
        ).fetchall()
        strong, weak = [], []
        for hit in hits:
            if not pattern.search(hit["text"]):
                continue
            # 위임을 받아 정한 조문은 "법 제N조…에서 '대통령령으로 정하는 …'이란" 식으로 쓴다.
            if DELEGATION_MARK in hit["text"]:
                strong.append(hit)
            elif _APPLY_PATTERN.search(hit["text"], pattern.search(hit["text"]).end()):
                weak.append(hit)
        # 위임 문구가 있는 조문이 있으면 그것만, 없으면 "법 제N조에 따라…" 인용 조문을 후보로 쓴다.
        for hit in strong or weak:
            pair = (src_key, _unit_key(hit))
            if pair not in found:
                found.append(pair)
    return found[:MAX_DELEGATIONS]


def covered(dec_key: str, expected_keys: list[str]) -> bool:
    """시행령 키가 이미 정답 근거(expected_keys)로 들어가 있는가. 같은 키이거나 상위 키면 참."""
    for exp in expected_keys:
        if exp == dec_key:
            return True
        e = exp.split(":")
        d = dec_key.split(":")
        if e[0] == d[0] and e[1] == d[1] and (not e[2] or e[2] == d[2]) and not e[3]:
            return True
    return False
