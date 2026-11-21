import pytest

from lexguard.gap import document
from lexguard.gap.document import DocumentError, load_document, split_clauses

DOC = """# 내부 관리계획

머리말 문단이다.

## 제1조(목적)

개인정보를 보호한다.

## 제2조(접속기록)

1. 접속기록은 6개월간 보관한다.
2. 월 1회 점검한다.
"""


def test_split_by_markdown_headings():
    clauses = split_clauses(DOC)
    assert [c.label for c in clauses] == ["내부 관리계획", "제1조(목적)", "제2조(접속기록)"]
    assert [c.id for c in clauses] == ["C001", "C002", "C003"]
    assert "6개월간 보관한다" in clauses[2].text
    assert clauses[2].text.startswith("## 제2조(접속기록)")  # 제목 줄을 포함한다
    assert clauses[1].line == 5  # 문서 안의 시작 줄


def test_article_lines_without_markdown_heading_start_a_clause():
    text = "제1조(목적) 보호한다.\n세부 설명이다.\n\n**제2조(범위)**\n모든 임직원에 적용한다.\n"
    clauses = split_clauses(text)
    assert [c.label for c in clauses] == ["제1조(목적) 보호한다.", "제2조(범위)"]
    assert "세부 설명" in clauses[0].text and "모든 임직원" in clauses[1].text


def test_long_section_is_split_at_list_items():
    items = "\n".join(f"{i}. " + "가" * 120 for i in range(1, 9))
    clauses = split_clauses(f"## 제3조(긴 조항)\n\n{items}\n")
    assert len(clauses) >= 2
    assert clauses[0].label == "제3조(긴 조항)"
    assert clauses[1].label == "제3조(긴 조항) (계속 2)"
    joined = "\n".join(c.text for c in clauses)
    assert all(f"{i}. " in joined for i in range(1, 9))  # 내용이 빠지지 않는다


def test_headings_without_body_are_skipped():
    clauses = split_clauses("# 제목만\n\n## 제1조(내용)\n본문\n")
    assert [c.label for c in clauses] == ["제1조(내용)"]


def test_load_document_reads_text_and_hashes(tmp_path):
    path = tmp_path / "plan.md"
    path.write_text(DOC, encoding="utf-8")
    doc = load_document(path)
    assert doc.name == "plan.md" and len(doc.sha256) == 64
    assert doc.clause("C003").label == "제2조(접속기록)"
    assert doc.clause("C999") is None
    path.write_text(DOC + "\n추가", encoding="utf-8")
    assert load_document(path).sha256 != doc.sha256  # 내용이 바뀌면 해시가 바뀐다


def test_load_document_accepts_utf8_bom(tmp_path):
    path = tmp_path / "bom.txt"
    path.write_bytes("﻿## 제1조(목적)\n본문".encode())
    assert load_document(path).clauses[0].label == "제1조(목적)"


def test_load_document_rejects_bad_input(tmp_path, monkeypatch):
    with pytest.raises(DocumentError, match="지원하지 않는 형식"):
        load_document(tmp_path / "a.docx")
    with pytest.raises(DocumentError, match="찾을 수 없습니다"):
        load_document(tmp_path / "missing.md")
    empty = tmp_path / "empty.md"
    empty.write_text("   \n", encoding="utf-8")
    with pytest.raises(DocumentError, match="빈 문서"):
        load_document(empty)
    bad = tmp_path / "bad.md"
    bad.write_bytes(b"\xff\xfe\x00\x01")
    with pytest.raises(DocumentError, match="UTF-8"):
        load_document(bad)
    big = tmp_path / "big.md"
    big.write_text(DOC, encoding="utf-8")
    monkeypatch.setattr(document, "MAX_BYTES", 10)
    with pytest.raises(DocumentError, match="너무 큽니다"):
        load_document(big)
    with pytest.raises(DocumentError):  # 폴더는 파일이 아니다
        load_document(tmp_path)
