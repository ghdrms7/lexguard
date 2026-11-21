"""요건에 대응하는 지침 후보 조항 찾기. 키워드 점수에 선택적으로 의미 유사도를 더한다 (LLM 호출 없음)."""

import math
import re
from dataclasses import dataclass

from lexguard.gap.document import Clause
from lexguard.requirements.models import Requirement
from lexguard.retriever.query import token_variants

_TOKEN = re.compile(r"[가-힣A-Za-z0-9]+")
# 요건·점검 포인트 문장에 흔하게 나오는 말 (후보 조항을 고르는 데 도움이 되지 않는다)
_COMMON = frozenset(
    {"지침", "규정", "규정되어", "있는가", "하여야", "한다", "경우", "대한", "관한", "사항",
     "명시되어", "있는", "해당", "또는", "그리고", "등을", "이상", "이내", "개인정보처리자",
     "개인정보취급자", "지침에", "여부", "아니면", "없음", "해당없음", "조문", "확인"}
)  # fmt: skip
RRF_K = 60
MIN_RELATIVE_SCORE = 0.3


@dataclass(frozen=True)
class Candidate:
    clause: Clause
    score: float
    matched: list[str]

    def to_dict(self) -> dict:
        """요건 쪽에는 조항 ID와 점수만 싣는다. 본문은 응답의 clauses에 한 번만 담는다."""
        return {
            "clause_id": self.clause.id,
            "score": round(self.score, 3),
            "matched": self.matched[:6],
        }


def query_tokens(req: Requirement) -> list[str]:
    """요건 제목·점검 포인트·요건 문장에서 검색어를 뽑는다. 조사 변형은 짧은 형태를 함께 쓴다."""
    text = f"{req.title} {req.check_point} {req.requirement_text}"
    seen: dict[str, None] = {}
    for token in _TOKEN.findall(text):
        if len(token) < 2 or token in _COMMON:
            continue
        for variant in token_variants(token):
            if len(variant) >= 2 and variant not in _COMMON:
                seen.setdefault(variant)
    return list(seen)


def keyword_scores(req: Requirement, clauses: list[Clause]) -> dict[str, tuple[float, list[str]]]:
    """조항별 (점수, 일치한 검색어). 드문 검색어가 많이 맞을수록 점수가 높다."""
    compact = {c.id: re.sub(r"\s+", "", c.text) for c in clauses}
    tokens = query_tokens(req)
    total = len(clauses)
    df = {t: sum(t in text for text in compact.values()) for t in tokens}
    out: dict[str, tuple[float, list[str]]] = {}
    for c in clauses:
        matched = [t for t in tokens if df[t] and t in compact[c.id]]
        # 두 글자 검색어 하나만 겹치는 것은 우연한 일치("시간", "이용")가 많아 후보로 보지 않는다
        if len(matched) < 2 and not any(len(t) >= 3 for t in matched):
            continue
        # 긴 검색어일수록 우연히 겹칠 가능성이 낮아 가중한다
        score = sum(math.log(1 + total / df[t]) * min(len(t), 6) / 6 for t in matched)
        if matched:
            out[c.id] = (score, matched)
    return out


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))  # 임베딩은 정규화되어 있다


def find_candidates(
    req: Requirement,
    clauses: list[Clause],
    *,
    top_k: int = 3,
    clause_vectors: dict[str, list[float]] | None = None,
    query_vector: list[float] | None = None,
) -> list[Candidate]:
    """키워드 순위와 (있으면) 의미 유사도 순위를 RRF로 합쳐 상위 후보 조항을 돌려준다."""
    by_id = {c.id: c for c in clauses}
    kw = keyword_scores(req, clauses)
    kw_rank = sorted(kw, key=lambda cid: -kw[cid][0])
    if kw_rank:  # 1위 점수의 일정 비율에 못 미치는 약한 일치는 후보에서 뺀다
        floor = MIN_RELATIVE_SCORE * kw[kw_rank[0]][0]
        kw_rank = [cid for cid in kw_rank if kw[cid][0] >= floor]

    sem_rank: list[str] = []
    if clause_vectors and query_vector is not None:
        sims = {cid: _cosine(query_vector, vec) for cid, vec in clause_vectors.items()}
        sem_rank = sorted(sims, key=lambda cid: -sims[cid])[: top_k + 2]

    fused: dict[str, float] = {}
    for rank_list in (kw_rank[: top_k + 2], sem_rank):
        for pos, cid in enumerate(rank_list):
            fused[cid] = fused.get(cid, 0.0) + 1.0 / (RRF_K + pos + 1)
    order = sorted(fused, key=lambda cid: -fused[cid])[:top_k]
    return [Candidate(by_id[cid], fused[cid] * 100, kw.get(cid, (0.0, []))[1]) for cid in order]
