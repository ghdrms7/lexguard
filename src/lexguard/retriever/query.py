"""질의 전처리: 약칭 재작성, 조문 참조 추출, 키워드 토큰화."""

import re
from dataclasses import dataclass

_ARTICLE_REF = re.compile(r"제?\s*(\d+)\s*조(?:\s*의\s*(\d+))?")
_TOKEN_SPLIT = re.compile(r"[^0-9A-Za-z가-힣]+")

# 의미 없이 자주 붙는 질문 표현. 형태소 분석기를 쓰지 않으므로 최소한만 둔다.
STOPWORDS = frozenset(
    {
        "몇",
        "얼마",
        "무엇",
        "어떤",
        "어떻게",
        "얼마나",
        "알려줘",
        "알려주세요",
        "해야",
        "하나요",
        "있나요",
        "되나요",
        "인가요",
        "무엇인가요",
        "뭐야",
        "해줘",
        "때문",
        "대한",
        "관한",
        "경우에는",
        "해도",
        "되나",
        "하는",
    }
)


_ARTICLE_ARG = re.compile(r"\s*제?\s*(\d+)\s*(?:조?\s*(?:의|-)\s*(\d+))?\s*조?\s*")


def parse_article_no(raw: str) -> str | None:
    """'29', '제7조의2', '7의2', '7-2' → 조 번호 키('29', '7-2'). 해석할 수 없으면 None."""
    m = _ARTICLE_ARG.fullmatch(raw)
    if not m:
        return None
    return f"{m.group(1)}-{m.group(2)}" if m.group(2) else m.group(1)


def article_label(article_no: str) -> str:
    """조 번호 키를 표기로. '29' → '제29조', '7-2' → '제7조의2'."""
    return "제" + article_no.replace("-", "조의") + ("" if "-" in article_no else "조")


@dataclass(frozen=True)
class ArticleRef:
    """질의에서 찾은 '법령 + 조' 참조."""

    law_name: str
    article_no: str  # 예: "29", "7-2"


@dataclass(frozen=True)
class ParsedQuery:
    original: str
    rewritten: str  # 약칭을 정식 명칭으로 바꾼 질의
    refs: list[ArticleRef]
    tokens: list[str]  # 키워드 검색에 쓸 토큰


def rewrite_aliases(query: str, aliases: dict[str, str]) -> str:
    """질의 속 약칭을 정식 명칭으로 바꾼다. 긴 약칭부터 치환한다."""
    for alias in sorted(aliases, key=len, reverse=True):
        query = query.replace(alias, aliases[alias])
    return query


def _find_law_mentions(text: str, law_names: list[str]) -> list[tuple[int, int, str]]:
    """질의에서 법령명이 나타난 구간 (시작, 끝, 이름). 긴 이름이 짧은 이름을 가린다."""
    taken: list[tuple[int, int, str]] = []
    for name in sorted(law_names, key=len, reverse=True):
        for m in re.finditer(re.escape(name), text):
            s, e = m.span()
            if not any(s < te and ts < e for ts, te, _ in taken):
                taken.append((s, e, name))
    return sorted(taken)


def parse_query(query: str, aliases: dict[str, str], law_names: list[str]) -> ParsedQuery:
    """약칭 재작성 → 법령명·조문 참조 추출 → 나머지 문장을 토큰화한다."""
    rewritten = rewrite_aliases(query, aliases)
    mentions = _find_law_mentions(rewritten, law_names)

    refs: list[ArticleRef] = []
    consumed: list[tuple[int, int]] = [(s, e) for s, e, _ in mentions]
    for m in _ARTICLE_REF.finditer(rewritten):
        consumed.append(m.span())  # 조 번호 자체는 키워드로 쓸모가 없어 토큰에서 뺀다
        before = [name for s, _, name in mentions if s < m.start()]
        if not before:  # 어느 법의 조인지 알 수 없으면 참조로 보지 않는다
            continue
        no = f"{m.group(1)}-{m.group(2)}" if m.group(2) else m.group(1)
        refs.append(ArticleRef(before[-1], no))

    rest = "".join(
        " " if any(s <= i < e for s, e in consumed) else ch for i, ch in enumerate(rewritten)
    )
    tokens = [t for t in _TOKEN_SPLIT.split(rest) if len(t) >= 2 and t not in STOPWORDS]
    return ParsedQuery(query, rewritten, refs, tokens)


def token_variants(token: str) -> list[str]:
    """조사 차이("접속기록은"/"접속기록을")에 대응하려고 끝 1~2글자를 뺀 변형을 함께 만든다."""
    variants = [token]
    for cut in (1, 2):
        if len(token) - cut >= 2:
            variants.append(token[:-cut])
    return variants
