"""요건(Requirement) 데이터 모델과 YAML 입출력 (F5)."""

from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml

REQUIRED_TEXT_FIELDS = (
    "req_id",
    "title",
    "requirement_text",
    "check_point",
    "category",
    "applies_to",
)


class RequirementError(ValueError):
    """요건 파일을 읽을 수 없는 형식 오류."""


@dataclass
class Requirement:
    req_id: str
    source_keys: list[str]
    title: str
    requirement_text: str
    check_point: str
    category: str
    applies_to: str
    source_effective_date: str = ""  # 요건을 작성할 때 기준으로 삼은 원문의 시행일
    reviewed: bool = False  # 사람이 원문과 대조해 확정했는지
    origin: str = field(default="", compare=False)  # 읽어 온 파일 이름 (저장하지 않음)

    def to_dict(self) -> dict:
        data = asdict(self)
        data.pop("origin")
        return data


def parse_requirement(raw: dict, origin: str) -> Requirement:
    if not isinstance(raw, dict):
        raise RequirementError(f"{origin}: 요건은 키-값 형태여야 합니다 ({raw!r})")
    keys = raw.get("source_keys") or []
    if not isinstance(keys, list):
        raise RequirementError(f"{origin}: {raw.get('req_id')}: source_keys는 목록이어야 합니다")
    return Requirement(
        req_id=str(raw.get("req_id") or "").strip(),
        source_keys=[str(k).strip() for k in keys],
        title=str(raw.get("title") or "").strip(),
        requirement_text=str(raw.get("requirement_text") or "").strip(),
        check_point=str(raw.get("check_point") or "").strip(),
        category=str(raw.get("category") or "").strip(),
        applies_to=str(raw.get("applies_to") or "").strip(),
        source_effective_date=str(raw.get("source_effective_date") or "").strip(),
        reviewed=bool(raw.get("reviewed", False)),
        origin=origin,
    )


def load_requirements(directory: Path | str) -> list[Requirement]:
    """디렉터리의 *.yaml을 파일 이름 순으로 읽는다. 각 파일은 `requirements:` 목록을 가진다."""
    result: list[Requirement] = []
    for path in sorted(Path(directory).glob("*.yaml")):
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as e:
            raise RequirementError(f"{path.name}: YAML 오류: {e}") from e
        items = data.get("requirements") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise RequirementError(f"{path.name}: 최상위에 `requirements:` 목록이 필요합니다")
        result += [parse_requirement(item, path.name) for item in items]
    return result
