"""사내 지침 문서 읽기와 조항 분해 (F6). .md/.txt를 조항(clause) 단위로 나눈다.

지침 문서는 사내 정보다. 읽기만 하고 저장하지 않으며, 도구 응답에는 요건과 관련된
후보 조항만 싣는다.
"""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

ALLOWED_SUFFIXES = (".md", ".markdown", ".txt")
MAX_BYTES = 1_000_000
CHUNK_LIMIT = 600  # 한 조항 본문이 이보다 길면 문단·목록 항목 경계에서 나눈다

_MD_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_ARTICLE = re.compile(r"^\W*제\s*\d+\s*조(?:\s*의\s*\d+)?\s*[(（]")
_EMPHASIS = re.compile(r"[*_`]+")


class DocumentError(ValueError):
    """지침 문서를 읽을 수 없는 경우."""


@dataclass(frozen=True)
class Clause:
    id: str  # C001, C002, ...
    label: str  # 소속 제목 (예: "제8조(접속기록의 보관)")
    text: str  # 제목 줄을 포함한 본문
    line: int  # 문서 안의 시작 줄 번호(1부터)

    def to_dict(self) -> dict:
        return {"clause_id": self.id, "label": self.label, "text": self.text, "line": self.line}


@dataclass(frozen=True)
class GuidelineDocument:
    path: Path
    name: str
    sha256: str
    clauses: list[Clause]

    def clause(self, clause_id: str) -> Clause | None:
        return next((c for c in self.clauses if c.id == clause_id), None)


def _heading_of(line: str) -> str | None:
    """제목 줄이면 강조 기호를 뺀 제목, 아니면 None. (# 제목, 제N조(…) 제목)"""
    m = _MD_HEADING.match(line)
    if m:
        return _EMPHASIS.sub("", m.group(2)).strip()
    plain = _EMPHASIS.sub("", line).strip()
    if _ARTICLE.match(plain):
        return plain
    return None


def _split_long(lines: list[tuple[int, str]]) -> list[list[tuple[int, str]]]:
    """긴 본문을 빈 줄·목록 항목 경계에서 CHUNK_LIMIT 안팎으로 나눈다."""
    groups: list[list[tuple[int, str]]] = []
    for no, text in lines:
        starts_item = bool(re.match(r"^\s*(?:[-*]\s|\d+[.)]\s|[①-⑳]|[가-하][.)]\s)", text))
        if not groups or (starts_item and sum(len(t) for _, t in groups[-1]) >= CHUNK_LIMIT):
            groups.append([])
        groups[-1].append((no, text))
    return groups


def split_clauses(text: str) -> list[Clause]:
    blocks: list[tuple[str, list[tuple[int, str]]]] = []  # (제목, [(줄번호, 줄)])
    label = ""
    body: list[tuple[int, str]] = []

    def flush() -> None:
        content = body[1:] if label else body  # 제목 줄 자체는 본문으로 세지 않는다
        if any(t.strip() for _, t in content):
            blocks.append((label, list(body)))

    for no, line in enumerate(text.splitlines(), 1):
        heading = _heading_of(line)
        if heading is not None:
            flush()
            label, body = heading, [(no, line)]
        else:
            body.append((no, line))
    flush()

    clauses: list[Clause] = []
    for block_label, lines in blocks:
        content = "\n".join(t for _, t in lines).strip()
        parts = [lines] if len(content) <= CHUNK_LIMIT else _split_long(lines)
        for n, part in enumerate(parts, 1):
            body_text = "\n".join(t for _, t in part).strip()
            if not body_text:
                continue
            suffix = f" (계속 {n})" if n > 1 else ""
            first_line = next((no for no, t in part if t.strip()), part[0][0])
            clauses.append(
                Clause(
                    f"C{len(clauses) + 1:03d}",
                    (block_label or "(제목 없음)") + suffix,
                    body_text,
                    first_line,
                )
            )
    return clauses


def load_document(path: Path | str) -> GuidelineDocument:
    p = Path(path)
    if p.suffix.lower() not in ALLOWED_SUFFIXES:
        raise DocumentError(
            f"지원하지 않는 형식입니다: {p.suffix or '(확장자 없음)'} "
            f"({', '.join(ALLOWED_SUFFIXES)}만 읽을 수 있습니다)"
        )
    if not p.is_file():
        raise DocumentError(f"파일을 찾을 수 없습니다: {p}")
    size = p.stat().st_size
    if size > MAX_BYTES:
        raise DocumentError(f"파일이 너무 큽니다: {size:,}바이트 (최대 {MAX_BYTES:,})")
    raw = p.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise DocumentError("UTF-8 텍스트가 아닙니다") from e
    clauses = split_clauses(text)
    if not clauses:
        raise DocumentError("조항으로 나눌 내용이 없습니다 (빈 문서)")
    return GuidelineDocument(p.resolve(), p.name, hashlib.sha256(raw).hexdigest(), clauses)
