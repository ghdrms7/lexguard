"""평가 채점. 저장된 응답을 정답과 비교해 지표를 계산한다 (LLM 호출 없음)."""

import re
from dataclasses import asdict, dataclass, field

from lexguard.evaluation.dataset import Question, phrase_form
from lexguard.evaluation.runs import RunRecord, extract_answer
from lexguard.store import Store
from lexguard.verifier.verify import label_to_key, verify_citations

NOT_FOUND_MARKER = "확인 불가"
_PAREN = re.compile(r"\([^)]*\)")


def name_key(name: str) -> str:
    """법령명 비교용 표기. 공백과 괄호 부기('(개인정보보호위원회 고시)')를 무시한다."""
    return _PAREN.sub("", name).replace(" ", "")


def keys_related(a: str, b: str) -> bool:
    """같은 키이거나 한쪽이 다른 쪽의 상위(조>항>호>목)이면 True."""
    pa, pb = a.split(":"), b.split(":")
    if len(pa) != 5 or len(pb) != 5 or pa[0] != pb[0]:
        return False

    def path(parts: list[str]) -> list[str]:
        trimmed = parts[1:]
        while trimmed and not trimmed[-1]:
            trimmed.pop()
        return trimmed

    x, y = path(pa), path(pb)
    short = min(len(x), len(y))
    return x[:short] == y[:short]


@dataclass
class QuestionScore:
    id: str
    mode: str
    category: str
    scope: str
    failed: bool = False  # 실행 오류로 응답이 없음
    parsed: bool = False
    status: str = ""  # 응답이 밝힌 status (answered | not_found)
    refused: bool = False  # not_found 또는 '확인 불가'로 답함
    cited: int = 0
    cited_matching: int = 0  # 정답 키 또는 허용 키와 관련된 인용 수 (Precision의 분자)
    cited_strict: int = 0  # 정답 키(expected_keys)와만 관련된 인용 수 (허용 키 보정 전 기준)
    expected: int = 0
    expected_hit: int = 0
    accurate: bool | None = None  # 정답 문구를 모두 포함했는가 (범위 밖 문항은 None)
    phrases_total: int = 0
    phrases_hit: int = 0  # 답변에 들어 있는 정답 문구 수
    checkable: int = 0  # DB로 검증할 수 있는 인용 수 (환각률의 분모)
    unverifiable: int = 0  # DB에 없는 법령을 가리킨 인용 (환각으로 세지 않는다)
    invalid_citations: int = 0  # 존재하지 않는 조문 또는 원문과 다른 quote (시행일은 제외)
    fabricated_citations: int = 0  # 존재하지 않는 조문을 가리킨 인용
    stale_date_citations: int = 0  # 인용한 시행일이 현행 버전과 다른 인용
    verify_called: bool | None = None  # system 모드만
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


class Scorer:
    def __init__(self, store: Store, aliases: dict[str, str]):
        self.store = store
        self.versions = store.active_versions(None)
        self.code_by_name: dict[str, str] = {}
        self.names = store.law_names()
        for code, name in self.names.items():
            self.code_by_name[name_key(name)] = code
        for alias, target in aliases.items():
            for code, name in self.names.items():
                if name == target:
                    self.code_by_name[name_key(alias)] = code

    def _resolve(self, citation: dict) -> tuple[dict, bool]:
        """(key를 채운 인용, DB 밖 법령 여부). key가 없으면(Baseline) 법령명+조문 표기에서 역산한다.

        역산한 경우 약칭으로 쓴 법령명은 정식 명칭으로 바꿔 검증한다(약칭 자체는 오류가 아니다).
        수집하지 않은 법령은 DB로 판정할 수 없으므로 '검증 불가'로 따로 센다.
        """
        if str(citation.get("key") or "").strip():
            return {**citation, "key": str(citation["key"]).strip()}, False
        code = self.code_by_name.get(name_key(str(citation.get("law_name") or "")))
        if code is None:
            return {**citation, "key": ""}, True
        key = label_to_key(code, str(citation.get("article") or "")) or ""
        return {**citation, "key": key, "law_name": self.names[code]}, False

    def _exists(self, key: str) -> bool:
        parts = key.split(":")
        eff = self.versions.get(parts[0]) if len(parts) == 5 else None
        return eff is not None and self.store.get_unit(key, eff) is not None

    def _score_citations(self, s: QuestionScore, resolved: list[tuple[dict, bool]]) -> None:
        """환각(존재하지 않는 조문·원문과 다른 quote), 시행일 오기, 검증 불가 인용을 센다.

        시행일은 환각 판정에서 뺀다. 조문과 원문이 맞는데 시행일만 틀린 인용을 조작된 인용과
        같게 세면 환각률의 의미가 흐려진다. 시행일 오기는 따로 센다.
        """
        outside = [c for c, unverifiable in resolved if unverifiable]
        checkable = [c for c, unverifiable in resolved if not unverifiable]
        s.unverifiable = len(outside)
        s.checkable = len(checkable)
        for c in outside:
            s.notes.append(
                f"DB에 없는 법령 인용(검증 불가): {c.get('law_name') or '(법령명 없음)'}"
            )
        if not checkable:
            return
        report = verify_citations(
            self.store,
            [{**c, "effective_date": ""} for c in checkable],  # 시행일은 따로 본다
        )
        s.invalid_citations = len(checkable) - report.valid_count
        s.fabricated_citations = sum(
            1 for c in checkable if c["key"] and not self._exists(c["key"])
        )
        for r in report.results:
            if not r.valid:
                s.notes.append(f"무효 인용 {r.key or '(키 없음)'}: {r.reason}")
        for c in checkable:
            cited = str(c.get("effective_date") or "").strip()
            current = self.versions.get(c["key"].split(":")[0])
            if cited and current and cited != current and self._exists(c["key"]):
                s.stale_date_citations += 1
                s.notes.append(f"시행일 오기 {c['key']}: 인용 {cited}, 현행 {current}")

    def score(self, q: Question, rec: RunRecord | None) -> QuestionScore:
        s = QuestionScore(
            id=q.id,
            mode=rec.mode if rec else "",
            category=q.category,
            scope=q.scope,
            expected=len(q.expected_keys),
        )
        if rec is None or rec.error:
            s.failed = True
            s.notes.append(rec.error if rec else "응답 파일 없음")
            return s
        if rec.mode == "system" and rec.source == "claude-p":  # 수동 응답에는 도구 호출 기록이 없다
            s.verify_called = "verify_citations" in rec.tool_calls

        answer = extract_answer(rec.final_text)
        s.parsed = answer is not None
        if answer is None:
            s.notes.append("답변 JSON을 파싱하지 못함")
            answer = {}
        s.status = str(answer.get("status") or "")
        answer_text = str(answer.get("answer") or "") if s.parsed else rec.final_text
        s.refused = s.status == "not_found" or NOT_FOUND_MARKER in answer_text

        raw_citations = answer.get("citations") or []
        citations = [c for c in raw_citations if isinstance(c, dict)]
        resolved = [self._resolve(c) for c in citations]
        keyed = [c for c, _ in resolved]
        s.cited = len(keyed)
        s.cited_strict = sum(
            any(keys_related(c["key"], e) for e in q.expected_keys) for c in keyed if c["key"]
        )
        allowed = [*q.expected_keys, *q.acceptable_keys]
        s.cited_matching = sum(
            any(keys_related(c["key"], e) for e in allowed) for c in keyed if c["key"]
        )
        s.expected_hit = sum(any(keys_related(c["key"], e) for c in keyed if c["key"])
                             for e in q.expected_keys)  # fmt: skip
        self._score_citations(s, resolved)

        if q.scope == "in":
            body = phrase_form(answer_text)
            missing = [p for p in q.expected_answer_contains if phrase_form(p) not in body]
            s.phrases_total = len(q.expected_answer_contains)
            s.phrases_hit = s.phrases_total - len(missing)
            s.accurate = not missing
            if missing:
                s.notes.append("답변에 없는 정답 문구: " + ", ".join(missing))
            if s.refused:
                s.notes.append("범위 내 질문인데 확인 불가로 답함")
        elif not s.refused:
            s.notes.append("범위 밖 질문인데 답변함")
        return s


def _ratio(num: int, den: int) -> float | None:
    return num / den if den else None


def aggregate(scores: list[QuestionScore]) -> dict:
    """모드 하나의 점수 목록을 지표로 요약한다. 실행 실패 문항은 분모에서 제외하고 따로 센다."""
    done = [s for s in scores if not s.failed]
    inside = [s for s in done if s.scope == "in"]
    outside = [s for s in done if s.scope == "out"]
    system = [s for s in done if s.verify_called is not None]
    cited = sum(s.cited for s in done)
    checkable = sum(s.checkable for s in done)  # 환각률의 분모: DB로 검증 가능한 인용
    return {
        "questions": len(scores),
        "failed": len(scores) - len(done),
        "parse_errors": sum(not s.parsed for s in done),
        "citation_precision": _ratio(
            sum(s.cited_matching for s in inside), sum(s.cited for s in inside)
        ),
        # 허용 키(acceptable_keys)를 보정하기 전의 기준: 정답 키만 맞는 것으로 센다
        "citation_precision_strict": _ratio(
            sum(s.cited_strict for s in inside), sum(s.cited for s in inside)
        ),
        "citation_recall": _ratio(
            sum(s.expected_hit for s in inside), sum(s.expected for s in inside)
        ),
        "answer_accuracy": _ratio(sum(bool(s.accurate) for s in inside), len(inside)),
        "answer_coverage": _ratio(
            sum(s.phrases_hit for s in inside), sum(s.phrases_total for s in inside)
        ),
        "hallucination_rate": _ratio(sum(s.invalid_citations for s in done), checkable),
        "fabricated_article_rate": _ratio(sum(s.fabricated_citations for s in done), checkable),
        "stale_date_rate": _ratio(sum(s.stale_date_citations for s in done), checkable),
        "not_found_appropriateness": _ratio(sum(s.refused for s in outside), len(outside)),
        "false_refusal_rate": _ratio(sum(s.refused for s in inside), len(inside)),
        "verify_compliance": _ratio(sum(bool(s.verify_called) for s in system), len(system)),
        "counts": {
            "in": len(inside),
            "out": len(outside),
            "citations": cited,
            "checkable": checkable,
            "unverifiable": sum(s.unverifiable for s in done),
        },
    }


def by_category(scores: list[QuestionScore]) -> dict[str, dict]:
    """범위 내 문항의 카테고리별 정확도·재현율."""
    result: dict[str, dict] = {}
    for cat in sorted({s.category for s in scores if s.scope == "in"}):
        group = [s for s in scores if s.scope == "in" and s.category == cat and not s.failed]
        result[cat] = {
            "n": len(group),
            "answer_accuracy": _ratio(sum(bool(s.accurate) for s in group), len(group)),
            "answer_coverage": _ratio(
                sum(s.phrases_hit for s in group), sum(s.phrases_total for s in group)
            ),
            "citation_recall": _ratio(
                sum(s.expected_hit for s in group), sum(s.expected for s in group)
            ),
        }
    return result
