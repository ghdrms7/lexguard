"""평가셋 검토 시트. 문항마다 질문·정답 후보·DB 원문을 한곳에 모아 사람이 대조하게 한다.

원문은 DB(법제처 API 응답)에서만 가져오고, 정답을 새로 만들지 않는다.
"""

import json
from pathlib import Path

from lexguard.config import DISCLAIMER
from lexguard.evaluation.dataset import Question, phrase_form
from lexguard.evaluation.delegation import covered, delegated_units
from lexguard.retriever.query import article_label
from lexguard.service import detect_unsupported_laws
from lexguard.store import Store

MAX_UNITS = 30  # 키 하나당 보여줄 최대 단위 수 (긴 조는 lexguard show로 확인)
INDENT = {"article": 0, "paragraph": 1, "item": 2, "subitem": 3}


def key_label(key: str, law_name: str) -> str:
    """'SAFE:8:1::' → '개인정보의 안전성 확보조치 기준 제8조 제1항'."""
    _, article, para, item, sub = key.split(":")
    text = f"{law_name} {article_label(article)}"
    if para:
        text += f" 제{para}항"
    if item:
        text += " 제" + item.replace("-", "호의") + ("" if "-" in item else "호")
    if sub:
        text += f" {sub}목"
    return text


def _level(row) -> str:
    if row["subitem_no"]:
        return "subitem"
    if row["item_no"]:
        return "item"
    return "paragraph" if row["paragraph_no"] else "article"


def key_section(key: str, store: Store, versions: dict[str, str]) -> tuple[list[str], str]:
    """(출력 줄, 원문 전체). 키가 DB에 없으면 경고 줄과 빈 원문."""
    parts = key.split(":")
    eff = versions.get(parts[0]) if len(parts) == 5 else None
    rows = store.get_descendants(key, eff) if eff else []
    if not rows:
        return [f"- ⚠ `{key}` — **현행 DB에 없는 키**"], ""
    head = f"- `{key}` — {key_label(key, rows[0]['law_name'])} (시행일 {eff})"
    lines = [head, ""]
    for row in rows[:MAX_UNITS]:
        text = row["text"].replace("\n", " ")
        lines.append("  > " + "&nbsp;&nbsp;" * INDENT[_level(row)] + text)
        lines.append("  >")  # 빈 인용 줄이 없으면 마크다운이 단위들을 한 문단으로 합친다
    if len(rows) > MAX_UNITS:
        lines.append(f"  > … 단위 {len(rows) - MAX_UNITS}개 생략 (`lexguard show`로 확인)")
    lines.append("")
    return lines, " ".join(r["text"] for r in rows)


class _Delegated:
    """위임 시행령 조문 섹션: 출력 줄과 원문 합본."""

    def __init__(self, lines: list[str], text: str):
        self.lines = lines
        self.text = text


def _delegation_block(q: Question, store, versions) -> _Delegated:
    pairs: list[tuple[str, str]] = []
    for key in q.expected_keys:
        for pair in delegated_units(key, store, versions):
            if pair not in pairs:
                pairs.append(pair)
    if not any(not covered(d, q.expected_keys) for _, d in pairs):
        return _Delegated([], "")
    lines = [
        "**⚠ 정답 근거에 빠졌을 수 있는 위임 시행령 조문** (자동 연결 — 위 조문의 \"대통령령으로 정하는 …\"을 시행령 본문에서 인용 문구로 찾은 것. 위임 관계가 맞는지는 본문 확인)",
        "",
    ]
    text = ""
    shown: set[str] = set()
    for src, dec_key in pairs:
        # 이미 정답 근거로 위에 보이는 조문은 되풀이하지 않는다. 빠진 후보만 보여 준다.
        if dec_key in shown or covered(dec_key, q.expected_keys):
            continue
        shown.add(dec_key)
        section, body = key_section(dec_key, store, versions)
        lines += [f"**위임한 곳:** `{src}` (정답 근거에 추가할지 검토)", ""]
        lines += section
        text += " " + body
    return _Delegated(lines, text)


def _question_block(q: Question, store, versions, laws: list[str], aliases) -> list[str]:
    mark = "✅ 검토 완료" if q.reviewed else "⬜ 검토 전"
    lines = [
        f"## {q.id} · {q.category} · {'범위 내' if q.scope == 'in' else '범위 밖'} · {mark}",
        "",
    ]
    lines += [f"**질문:** {q.question}", ""]

    if q.scope == "out":
        found = detect_unsupported_laws(q.question, laws, aliases)
        lines += [
            "**정답:** 수집한 법령으로 답할 수 없어야 한다 (`확인 불가`).",
            f"- 질문에서 감지된 미수집 법령: {', '.join(found) if found else '(없음 — 확인 필요)'}",
            f"- 수집한 법령: {', '.join(laws)}",
            "",
            "- [ ] 이 질문에 수집한 법령의 조문이 근거가 될 수 없다",
        ]
        return lines + [""]

    body = ""
    lines += ["**정답 근거 후보** (`expected_keys`)", ""]
    for key in q.expected_keys:
        section, text = key_section(key, store, versions)
        lines += section
        body += " " + text

    # 법 조문의 "대통령령으로 정하는 …"이 가리키는 시행령 조문을 자동으로 붙인다.
    delegated = _delegation_block(q, store, versions)
    lines += delegated.lines
    lines += ["**답변에 들어가야 할 문구** (`expected_answer_contains`)", ""]
    normalized = phrase_form(body)
    extra = phrase_form(delegated.text)
    for phrase in q.expected_answer_contains:
        form = phrase_form(phrase)
        if form in normalized:
            lines.append(f"- ✔ 원문에 있음: 「{phrase}」")
        elif form in extra:
            lines.append(
                f"- ⚠ 정답 근거에는 없고 위임 시행령에만 있음: 「{phrase}」 (시행령 키를 정답 근거에 추가)"
            )
        else:
            lines.append(f"- ⚠ 원문에 없음: 「{phrase}」")
    lines += [
        "",
        "- [ ] 질문이 위 원문만으로 답할 수 있는 질문이다",
        "- [ ] 정답 근거가 충분하고 빠진 조문이 없다",
        "- [ ] 포함 문구가 답의 핵심이다 (너무 길거나 표현이 갈릴 수 있는 문구가 아니다)",
        "",
    ]
    return lines


def build_sheet(
    questions: list[Question], store: Store, aliases: dict[str, str], as_of: str
) -> str:
    versions = store.active_versions(None)
    laws = sorted(set(store.law_names().values()))
    done = sum(q.reviewed for q in questions)
    lines = [
        "# 평가셋 검토 시트",
        "",
        f"> {DISCLAIMER} 기준일: {as_of}",
        "",
        "문항별로 질문·정답 근거 후보·DB 원문을 모았다. 원문과 대조해 맞으면 아래 명령으로 확정한다.",
        "",
        "```",
        "lexguard eval approve Q001 Q002 ...   # reviewed: true 로 표시",
        "lexguard eval check                   # 형식·원문 대조 확인",
        "```",
        "",
        "법령 DB 시행일: " + ", ".join(f"{c} {d}" for c, d in sorted(versions.items())),
        "",
        f"검토 완료 {done} / {len(questions)}",
        "",
        "| ID | 분류 | 범위 | 정답 키 | 상태 |",
        "|---|---|---|---|---|",
    ]
    for q in questions:
        keys = "<br>".join(f"`{k}`" for k in q.expected_keys) or "-"
        state = "✅" if q.reviewed else "⬜"
        lines.append(
            f"| {q.id} | {q.category} | {'내' if q.scope == 'in' else '밖'} | {keys} | {state} |"
        )
    lines.append("")
    for q in questions:
        lines += ["---", ""]
        lines += _question_block(q, store, versions, laws, aliases)
    return "\n".join(lines) + "\n"


def approve(path: Path, ids: set[str]) -> tuple[list[str], list[str]]:
    """지정한 문항의 reviewed를 true로 바꾼다. (바꾼 id, 없는 id). 다른 줄은 그대로 둔다."""
    changed: list[str] = []
    out: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            row = json.loads(stripped)
            if str(row.get("id")) in ids:
                if not row.get("reviewed"):
                    row["reviewed"] = True
                changed.append(str(row["id"]))
                line = json.dumps(row, ensure_ascii=False)
        out.append(line)
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return changed, sorted(ids - set(changed))
