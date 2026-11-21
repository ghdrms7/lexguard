"""요건 검토 시트와 확정 표시. 평가셋 검토와 같은 방식으로 사람이 원문과 대조한다."""

import re
from pathlib import Path

from lexguard.config import DISCLAIMER
from lexguard.evaluation.dataset import phrase_form
from lexguard.evaluation.sheet import key_section
from lexguard.requirements.models import Requirement
from lexguard.requirements.validate import numeric_claims
from lexguard.store import Store


def build_sheet(requirements: list[Requirement], store: Store, as_of: str) -> str:
    versions = store.active_versions(None)
    done = sum(r.reviewed for r in requirements)
    lines = [
        "# 요건 검토 시트",
        "",
        f"> {DISCLAIMER} 기준일: {as_of}",
        "",
        "요건마다 요약(요건 문장·점검 포인트)과 근거 조문 원문을 모았다. 원문과 대조해 맞으면 확정한다.",
        "",
        "```",
        "lexguard req approve REQ-SAFE-008-01 ...   # reviewed: true 로 표시",
        "lexguard req validate                      # 형식·근거 점검",
        "```",
        "",
        f"검토 완료 {done} / {len(requirements)}",
        "",
        "| 요건 ID | 분류 | 적용 대상 | 제목 | 상태 |",
        "|---|---|---|---|---|",
    ]
    for r in requirements:
        lines.append(
            f"| {r.req_id} | {r.category} | {r.applies_to} | {r.title} | {'✅' if r.reviewed else '⬜'} |"
        )
    lines.append("")
    for r in requirements:
        mark = "✅ 검토 완료" if r.reviewed else "⬜ 검토 전"
        lines += ["---", "", f"## {r.req_id} · {r.title} · {mark}", ""]
        lines += [
            f"- **분류:** {r.category} / **적용 대상:** {r.applies_to}",
            f"- **요건:** {r.requirement_text}",
            f"- **점검 포인트:** {r.check_point}",
            "",
            "**근거 조문 원문**",
            "",
        ]
        body = ""
        for key in r.source_keys:
            section, text = key_section(key, store, versions)
            lines += section
            body += " " + text
        claims = numeric_claims(r.requirement_text + " " + r.check_point)
        if claims:
            normalized = phrase_form(body)
            lines.append("**요건에 쓰인 수치의 원문 확인**")
            lines.append("")
            for claim in claims:
                ok = phrase_form(claim) in normalized
                lines.append(f"- {'✔ 원문에 있음' if ok else '⚠ 원문에 없음'}: {claim}")
            lines.append("")
        lines += [
            "- [ ] 요건 문장이 원문의 의미를 바꾸거나 빠뜨리지 않았다",
            "- [ ] 점검 포인트가 지침 문서에서 확인 가능한 문장이다",
            "- [ ] 적용 대상과 분류가 맞다",
            "",
        ]
    return "\n".join(lines) + "\n"


_ITEM_START = re.compile(r"^(\s*)-\s")
_REQ_ID_LINE = re.compile(r"^\s*(?:-\s+)?req_id:\s*(\S+)\s*$")
_REVIEWED_LINE = re.compile(r"^(\s*)(?:-\s+)?reviewed:\s*(?:true|false)\s*$")


def _blocks(lines: list[str]) -> list[tuple[int, int]]:
    """목록 항목(`- `로 시작) 하나하나의 [시작, 끝) 줄 범위. 가장 바깥 목록의 들여쓰기를 기준으로 한다."""
    starts = [
        (i, len(m.group(1))) for i, line in enumerate(lines) if (m := _ITEM_START.match(line))
    ]
    if not starts:
        return []
    top = min(indent for _, indent in starts)
    begins = [i for i, indent in starts if indent == top]
    return [(b, begins[n + 1] if n + 1 < len(begins) else len(lines)) for n, b in enumerate(begins)]


def approve(directory: Path | str, ids: set[str]) -> tuple[list[str], list[str]]:
    """지정한 요건의 reviewed를 true로 바꾼다. YAML의 다른 줄과 주석은 그대로 둔다.

    항목 안에서 키 순서가 달라도 찾고, `reviewed` 줄이 없으면 항목 끝에 추가한다.
    반환: (바꾼 id, 찾지 못한 id)
    """
    changed: list[str] = []
    for path in sorted(Path(directory).glob("*.yaml")):
        lines = path.read_text(encoding="utf-8").splitlines()
        dirty = False
        for begin, end in reversed(_blocks(lines)):  # 뒤에서부터 고쳐야 앞쪽 줄 번호가 유지된다
            req_id = next(
                (m.group(1) for line in lines[begin:end] if (m := _REQ_ID_LINE.match(line))), None
            )
            if req_id not in ids:
                continue
            for i in range(begin, end):
                r = _REVIEWED_LINE.match(lines[i])
                if r:
                    lines[i] = f"{r.group(1)}reviewed: true"
                    break
            else:  # reviewed 줄이 없으면 항목 끝(빈 줄 앞)에 같은 들여쓰기로 추가한다
                last = end
                while last > begin and not lines[last - 1].strip():
                    last -= 1
                indent = re.match(r"^(\s*)", lines[begin]).group(1) + "  "
                lines.insert(last, f"{indent}reviewed: true")
            changed.append(req_id)
            dirty = True
        if dirty:
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return sorted(changed), sorted(ids - set(changed))
