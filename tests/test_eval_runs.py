from pathlib import Path

from lexguard.evaluation.runs import (
    RunRecord,
    extract_answer,
    load_records,
    parse_stream,
    record_from_manual,
    save_record,
)

FIXTURE = Path(__file__).parent / "fixtures" / "claude_stream_oos.jsonl"


def test_parse_real_stream_output():
    out = parse_stream(FIXTURE.read_text(encoding="utf-8"))
    assert out["model"] == "claude-sonnet-5-5"
    assert out["tool_calls"] == ["search_law", "verify_citations"]  # 접두어는 제거한다
    assert out["duration_ms"] == 28152
    assert out["error"] == ""
    assert "확인 불가" in out["final_text"]
    answer = extract_answer(out["final_text"])
    assert answer["status"] == "not_found"
    assert answer["citations"] == []


def test_parse_stream_detects_errors_and_rate_limit():
    limited = '{"type":"result","is_error":true,"result":"Claude AI usage limit reached"}'
    out = parse_stream(limited)
    assert out["rate_limited"] is True
    assert "usage limit" in out["error"]

    other = '{"type":"result","is_error":true,"result":"boom"}'
    assert parse_stream(other)["rate_limited"] is False

    cut = parse_stream('{"type":"system","subtype":"init","model":"m"}\nnot json\n')
    assert "끊김" in cut["error"]


def test_extract_answer_variants():
    fenced = 'text\n```json\n{"answer": "a", "citations": [], "status": "answered"}\n```\n끝'
    assert extract_answer(fenced)["answer"] == "a"
    bare = '요약\n{"answer": "b", "citations": []}'
    assert extract_answer(bare)["answer"] == "b"
    two = '```json\n{"answer": "첫째"}\n```\n```json\n{"answer": "마지막"}\n```'
    assert extract_answer(two)["answer"] == "마지막"  # 마지막 블록이 최종 답변
    assert extract_answer("JSON 없음") is None
    assert extract_answer('```json\n{"other": 1}\n```') is None
    assert extract_answer("```json\n{깨진 json}\n```") is None


def test_record_roundtrip(tmp_path):
    rec = RunRecord(id="Q1", mode="system", question="q", final_text="t", tool_calls=["a"])
    path = save_record(tmp_path, rec)
    assert path == tmp_path / "system" / "Q1.json"
    assert load_records(tmp_path, "system") == {"Q1": rec}
    assert load_records(tmp_path, "baseline") == {}


def test_manual_record_accepts_bare_json_or_full_text():
    bare = record_from_manual("Q1", "system", "q", '{"answer": "a", "citations": []}', "now")
    assert bare.source == "manual"
    assert extract_answer(bare.final_text)["answer"] == "a"
    full = record_from_manual("Q1", "system", "q", '설명\n```json\n{"answer": "b"}\n```', "now")
    assert extract_answer(full.final_text)["answer"] == "b"
