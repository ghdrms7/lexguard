"""요건 검증 (`lexguard req validate`). 결정적 코드로 스키마와 원문 근거를 점검한다.

사람 검토를 대신하지는 않는다. 형식 오류, 존재하지 않는 조문, 원문에 없는 수치 같은
기계적으로 잡을 수 있는 문제만 걸러 낸다.
"""

import re
from dataclasses import dataclass, field

from lexguard.evaluation.dataset import phrase_form
from lexguard.requirements.models import REQUIRED_TEXT_FIELDS, Requirement
from lexguard.store import Store

REQ_ID = re.compile(r"^REQ-[A-Z0-9]+(?:-[A-Z0-9]+)*-\d{2,3}$")
# 기간·수량·횟수 같은 수치 주장. 숫자 뒤에 단위가 붙은 것만 본다 ("제8조", "제1항"은 제외)
NUMERIC_CLAIM = re.compile(
    r"(\d[\d,.]*)\s*(만\s*명|천\s*명|만\s*원|억\s*원|명|년|개월|월|일|시간|분|회|%|건)"
)


@dataclass
class ValidationReport:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    unreviewed: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def numeric_claims(text: str) -> list[str]:
    """'3년', '5만명'처럼 숫자+단위로 쓰인 수치 주장을 공백 없이 정리해 돌려준다."""
    return sorted(
        {m.group(1) + re.sub(r"\s", "", m.group(2)) for m in NUMERIC_CLAIM.finditer(text)}
    )


def source_text(req: Requirement, store: Store, versions: dict[str, str]) -> str:
    """근거 조문(하위 단위 포함)의 현행 원문을 이어 붙인다. 없는 키는 건너뛴다."""
    parts = []
    for key in req.source_keys:
        pieces = key.split(":")
        eff = versions.get(pieces[0]) if len(pieces) == 5 else None
        if eff:
            parts += [r["text"] for r in store.get_descendants(key, eff)]
    return " ".join(parts)


def _changed_keys(
    req: Requirement, store: Store, versions: dict[str, str]
) -> tuple[list[str], list[str]]:
    """기준 시행일 이후 근거 조문 본문이 바뀐 키와, 기준일 버전이 없어 비교하지 못한 키.

    법령 전체의 시행일이 달라도 근거 조문(하위 단위 포함)의 본문이 같으면 요건은 그대로다.
    """
    changed: list[str] = []
    unknown: list[str] = []
    for key in req.source_keys:
        code = key.split(":")[0]
        now = versions[code]
        if now == req.source_effective_date:
            continue
        old = {r["key"]: r["text"] for r in store.get_descendants(key, req.source_effective_date)}
        if not old:
            unknown.append(key)
            continue
        new = {r["key"]: r["text"] for r in store.get_descendants(key, now)}
        if old != new:
            changed.append(key)
    return changed, unknown


def validate(requirements: list[Requirement], store: Store) -> ValidationReport:
    report = ValidationReport()
    versions = store.active_versions(None)
    seen: set[str] = set()

    for req in requirements:
        where = f"{req.origin}: {req.req_id or '(req_id 없음)'}"
        for name in REQUIRED_TEXT_FIELDS:
            if not getattr(req, name):
                report.errors.append(f"{where}: '{name}'이(가) 비어 있습니다")
        if req.req_id and not REQ_ID.match(req.req_id):
            report.errors.append(f"{where}: req_id 형식이 맞지 않습니다 (예: REQ-SAFE-008-01)")
        if req.req_id in seen:
            report.errors.append(f"{where}: req_id가 중복됩니다")
        seen.add(req.req_id)

        if not req.source_keys:
            report.errors.append(f"{where}: source_keys가 비어 있습니다")
        missing = []
        for key in req.source_keys:
            pieces = key.split(":")
            eff = versions.get(pieces[0]) if len(pieces) == 5 else None
            if eff is None or store.get_unit(key, eff) is None:
                missing.append(key)
        for key in missing:
            report.errors.append(f"{where}: 근거 키 {key}가 현행 DB에 없습니다")

        if not req.source_effective_date:
            report.errors.append(f"{where}: source_effective_date가 비어 있습니다")
        elif not missing:
            changed, unknown = _changed_keys(req, store, versions)
            if changed:
                report.warnings.append(
                    f"{where}: 작성 기준 시행일 {req.source_effective_date} 이후 근거 조문이 "
                    f"바뀌었습니다: {', '.join(changed)} (요건 재검토)"
                )
            elif unknown:
                current = {versions[k.split(":")[0]] for k in unknown}
                report.warnings.append(
                    f"{where}: 작성 기준 시행일 {req.source_effective_date}과 현행 "
                    f"{', '.join(sorted(current))}이(가) 다르고 기준일 버전이 DB에 없어 "
                    "비교하지 못했습니다 (개정 여부 확인)"
                )

        if not missing and req.source_keys:
            body = phrase_form(source_text(req, store, versions))
            for label, text in (("requirement_text", req.requirement_text),
                                ("check_point", req.check_point)):  # fmt: skip
                for claim in numeric_claims(text):
                    if phrase_form(claim) not in body:
                        report.errors.append(
                            f"{where}: {label}의 수치 '{claim}'이(가) 근거 조문 원문에 없습니다"
                        )

        if not req.reviewed:
            report.unreviewed.append(req.req_id)

    if report.unreviewed:
        report.warnings.append(
            f"미검토 요건 {len(report.unreviewed)}개 (갭 분석에서 경고로 표시됩니다)"
        )
    return report
