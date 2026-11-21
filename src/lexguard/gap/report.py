"""갭 분석 엑셀 리포트(reports/gap_{문서명}_{날짜}.xlsx). 시트: 요약 / 상세 / 메타."""

from dataclasses import dataclass, field
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from lexguard.config import DISCLAIMER

VERDICTS = ("충족", "부분충족", "미충족", "해당없음")
FAILED = "검증 실패"
MISSING = "판정 누락"
ALL_STATES = (*VERDICTS, FAILED, MISSING)
_FILL = {
    "충족": "C6EFCE",
    "부분충족": "FFEB9C",
    "미충족": "FFC7CE",
    "해당없음": "E7E6E6",
    FAILED: "F4B084",
    MISSING: "BDD7EE",
}
DETAIL_HEADERS = (
    "요건ID", "법령·조항", "요건", "지침 해당 조항", "판정", "사유", "개선 권고",
    "검증 결과", "제출한 판정", "요건 검토 상태",
)  # fmt: skip


@dataclass
class Row:
    req_id: str
    law_ref: str
    law_name: str  # 법령별 충족률 집계용 (요건의 첫 근거 조문의 법령)
    requirement: str
    guideline_ref: str
    state: str  # ALL_STATES 중 하나 (최종 판정)
    reason: str
    recommendation: str
    verification: str  # "확인됨" | "실패: ..." | "판정 누락"
    submitted: str  # 클라이언트가 제출한 판정 (검증 실패 시 원래 값)
    reviewed: bool


@dataclass
class Meta:
    as_of: str
    document: str
    document_sha256: str
    model: str
    prompt_version: str
    law_versions: dict[str, str]  # 법령명 → "시행일 (수집일)"
    unreviewed: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


def counts(rows: list[Row]) -> dict[str, int]:
    return {state: sum(r.state == state for r in rows) for state in ALL_STATES}


def fulfilment_by_law(rows: list[Row]) -> list[tuple[str, int, int, int, float | None]]:
    """법령별 (충족, 부분충족, 미충족, 평가 대상, 충족률). 해당없음·검증 실패·누락은 제외한다."""
    result = []
    for law in sorted({r.law_name for r in rows}):
        group = [r for r in rows if r.law_name == law]
        met, partial, unmet = (
            sum(r.state == s for r in group) for s in ("충족", "부분충족", "미충족")
        )
        total = met + partial + unmet
        result.append((law, met, partial, unmet, (met / total) if total else None))
    return result


def _style_header(ws, row: int, width: int) -> None:
    for col in range(1, width + 1):
        cell = ws.cell(row=row, column=col)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="305496")
        cell.alignment = Alignment(vertical="center", wrap_text=True)


def build_workbook(rows: list[Row], meta: Meta) -> Workbook:
    wb = Workbook()

    summary = wb.active
    summary.title = "요약"
    summary["A1"] = "지침 갭 분석 요약"
    summary["A1"].font = Font(bold=True, size=14)
    summary["A2"] = f"{DISCLAIMER} 기준일: {meta.as_of}"
    summary["A3"] = f"대상 문서: {meta.document}"
    summary.append([])
    summary.append(["판정", "건수"])
    _style_header(summary, 5, 2)
    for state, n in counts(rows).items():
        summary.append([state, n])
        summary.cell(row=summary.max_row, column=1).fill = PatternFill(
            "solid", fgColor=_FILL[state]
        )
    summary.append(["합계", len(rows)])
    summary.append([])
    header_row = summary.max_row + 1
    summary.append(["법령", "충족", "부분충족", "미충족", "평가 대상", "충족률"])
    _style_header(summary, header_row, 6)
    for law, met, partial, unmet, rate in fulfilment_by_law(rows):
        summary.append(
            [law, met, partial, unmet, met + partial + unmet, "-" if rate is None else rate]
        )
        if rate is not None:
            summary.cell(row=summary.max_row, column=6).number_format = "0.0%"
    summary.append([])
    summary.append(
        ["충족률 = 충족 ÷ (충족 + 부분충족 + 미충족). 해당없음·검증 실패·판정 누락은 제외."]
    )
    summary.column_dimensions["A"].width = 38
    for col in "BCDEF":
        summary.column_dimensions[col].width = 12

    detail = wb.create_sheet("상세")
    detail.append(list(DETAIL_HEADERS))
    _style_header(detail, 1, len(DETAIL_HEADERS))
    for r in rows:
        detail.append([
            r.req_id, r.law_ref, r.requirement, r.guideline_ref, r.state, r.reason,
            r.recommendation, r.verification,
            r.submitted if r.state in (FAILED, MISSING) else "",
            "검토 완료" if r.reviewed else "미검토",
        ])  # fmt: skip
        detail.cell(row=detail.max_row, column=5).fill = PatternFill(
            "solid", fgColor=_FILL[r.state]
        )
    widths = (18, 32, 50, 44, 12, 44, 40, 34, 12, 12)
    for i, w in enumerate(widths, 1):
        detail.column_dimensions[get_column_letter(i)].width = w
    for row in detail.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    detail.freeze_panes = "A2"
    detail.auto_filter.ref = detail.dimensions

    info = wb.create_sheet("메타")
    info.append(["항목", "값"])
    _style_header(info, 1, 2)
    for label, value in (
        ("기준일", meta.as_of),
        ("대상 문서", meta.document),
        ("문서 SHA-256", meta.document_sha256),
        ("모델명 (클라이언트 보고값, 서버가 검증하지 않음)", meta.model or "(보고되지 않음)"),
        ("판정 규칙 버전", meta.prompt_version),
        ("고지", DISCLAIMER),
    ):
        info.append([label, value])
    for law, version in sorted(meta.law_versions.items()):
        info.append([f"법령: {law}", version])
    for label, ids in (
        ("미검토 요건", meta.unreviewed),
        ("검증 실패 요건", meta.failed),
        ("판정 누락 요건", meta.missing),
    ):
        info.append([f"{label} ({len(ids)}개)", ", ".join(ids) or "-"])
    info.column_dimensions["A"].width = 46
    info.column_dimensions["B"].width = 100
    for row in info.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    return wb


def unique_path(directory: Path, stem: str, day: str) -> Path:
    """gap_{문서명}_{날짜}.xlsx. 같은 이름이 있으면 _2, _3 … 을 붙인다 (덮어쓰지 않는다)."""
    base = directory / f"gap_{stem}_{day}.xlsx"
    path, n = base, 2
    while path.exists():
        path = directory / f"gap_{stem}_{day}_{n}.xlsx"
        n += 1
    return path


def save_workbook(rows: list[Row], meta: Meta, directory: Path, stem: str, day: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = unique_path(directory, stem, day)
    build_workbook(rows, meta).save(path)
    return path
