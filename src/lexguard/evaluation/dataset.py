"""평가셋(eval/dataset.jsonl) 로드와 검증.

정답은 사람이 법령 원문을 보고 확정한다. 이 모듈은 정답을 만들지 않고,
적힌 정답이 저장된 원문과 맞는지만 검사한다.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path

from lexguard.store import Store

SCOPES = ("in", "out")
_MIDDLE_DOTS = str.maketrans({"ㆍ": "·", "・": "·", "∙": "·", "‧": "·"})


def phrase_form(text: str) -> str:
    """정답 문구 비교용 표기. 공백을 모두 없애고 가운뎃점 변형을 하나로 맞춘다.

    인용 검증(quote)은 한 글자도 바꾸지 않는 엄격한 비교를 쓰지만, 답변 문구 포함 여부는
    '5만명'과 '5만 명', 'ㆍ'와 '·' 같은 표기 차이로 오답 처리되지 않게 느슨하게 본다.
    """
    return "".join(text.split()).translate(_MIDDLE_DOTS)


class DatasetError(ValueError):
    """평가셋 파일 형식 오류."""


@dataclass
class Question:
    id: str
    question: str
    scope: str  # in | out
    category: str
    expected_keys: list[str] = field(default_factory=list)
    expected_answer_contains: list[str] = field(default_factory=list)
    # 반드시 인용할 필요는 없지만 인용해도 틀리지 않은 관련 조문. Precision에만 반영하고 Recall에는 넣지 않는다.
    acceptable_keys: list[str] = field(default_factory=list)
    reviewed: bool = False  # 사람이 원문과 대조해 확정했는지

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "question": self.question,
            "scope": self.scope,
            "category": self.category,
            "expected_keys": self.expected_keys,
            "expected_answer_contains": self.expected_answer_contains,
            "acceptable_keys": self.acceptable_keys,
            "reviewed": self.reviewed,
        }


def _parse_line(no: int, line: str) -> Question:
    try:
        raw = json.loads(line)
    except ValueError as e:
        raise DatasetError(f"{no}번째 줄이 JSON이 아닙니다: {e}") from e
    for name in ("id", "question", "scope", "category"):
        if not str(raw.get(name, "")).strip():
            raise DatasetError(f"{no}번째 줄: '{name}'이(가) 비어 있습니다")
    return Question(
        id=str(raw["id"]).strip(),
        question=str(raw["question"]).strip(),
        scope=str(raw["scope"]).strip(),
        category=str(raw["category"]).strip(),
        expected_keys=[str(k) for k in raw.get("expected_keys", [])],
        expected_answer_contains=[str(s) for s in raw.get("expected_answer_contains", [])],
        acceptable_keys=[str(k) for k in raw.get("acceptable_keys", [])],
        reviewed=bool(raw.get("reviewed", False)),
    )


def load_dataset(path: Path | str) -> list[Question]:
    """JSONL을 읽는다. 빈 줄과 '#'로 시작하는 줄은 무시한다."""
    questions = []
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    for no, line in enumerate(lines, 1):
        if line.strip() and not line.lstrip().startswith("#"):
            questions.append(_parse_line(no, line))
    return questions


def select(questions: list[Question], *, reviewed_only: bool) -> list[Question]:
    return [q for q in questions if q.reviewed] if reviewed_only else list(questions)


def check_dataset(questions: list[Question], store: Store | None = None) -> list[str]:
    """문제점 목록을 돌려준다 (빈 목록이면 통과). store가 있으면 정답 키를 원문과 대조한다."""
    problems = []
    seen: set[str] = set()
    for q in questions:
        if q.id in seen:
            problems.append(f"{q.id}: id가 중복됩니다")
        seen.add(q.id)
        if q.scope not in SCOPES:
            problems.append(f"{q.id}: scope는 {'/'.join(SCOPES)} 중 하나여야 합니다 ({q.scope!r})")
        if q.scope == "out" and (
            q.expected_keys or q.expected_answer_contains or q.acceptable_keys
        ):
            problems.append(f"{q.id}: 범위 밖 문항은 정답 키·포함 문구·허용 키를 비워야 합니다")
        if q.scope == "in" and not q.expected_keys:
            problems.append(f"{q.id}: 범위 내 문항에는 expected_keys가 필요합니다")
        if q.scope == "in" and not q.expected_answer_contains:
            problems.append(f"{q.id}: 범위 내 문항에는 expected_answer_contains가 필요합니다")
        if store is not None and q.scope == "in":
            problems += _check_against_store(q, store)
    return problems


def _check_against_store(q: Question, store: Store) -> list[str]:
    problems = []
    texts = []
    versions = store.active_versions(None)
    for key in q.acceptable_keys:  # 허용 키는 원문 존재만 확인한다
        parts = key.split(":")
        eff = versions.get(parts[0]) if len(parts) == 5 else None
        if eff is None or store.get_unit(key, eff) is None:
            problems.append(f"{q.id}: 허용 키 {key}가 현행 DB에 없습니다")
    for key in q.expected_keys:
        parts = key.split(":")
        eff = versions.get(parts[0]) if len(parts) == 5 else None
        if eff is None or store.get_unit(key, eff) is None:
            problems.append(f"{q.id}: 정답 키 {key}가 현행 DB에 없습니다")
            continue
        texts += [r["text"] for r in store.get_descendants(key, eff)]
    if texts:
        body = phrase_form(" ".join(texts))
        for phrase in q.expected_answer_contains:
            if phrase_form(phrase) not in body:
                problems.append(
                    f"{q.id}: '{phrase}'이(가) 정답 조문 원문에 없습니다 "
                    "(원문 표현이 아니면 의도한 것인지 확인)"
                )
    return problems
