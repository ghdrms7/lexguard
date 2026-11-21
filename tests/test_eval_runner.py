import subprocess
from pathlib import Path

from lexguard.config import PROJECT_ROOT
from lexguard.evaluation import runner
from lexguard.evaluation.dataset import Question
from lexguard.evaluation.runs import load_records

STREAM = (Path(__file__).parent / "fixtures" / "claude_stream_oos.jsonl").read_text("utf-8")
LIMIT = '{"type":"result","is_error":true,"result":"Claude usage limit reached"}'


def questions(n=4):
    return [
        Question(id=f"Q{i}", question=f"질문 {i}", scope="out", category="c", reviewed=True)
        for i in range(1, n + 1)
    ]


class FakeClaude:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    def __call__(self, cmd, cwd, timeout):
        self.calls.append((cmd, cwd))
        out = self.outputs.pop(0)
        if isinstance(out, Exception):
            raise out
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")


def run(tmp_path, fake, mode="system", **kw):
    return runner.run_batch(
        questions(), tmp_path, mode, runner=fake, sleep=lambda s: None, version="2.1.test", **kw
    )


def test_system_command_connects_only_lexguard_tools():
    cmd = runner.build_command("질문", "system", Path("mcp.json"), None)
    assert cmd[:3] == ["claude", "-p", "질문"]
    assert "--strict-mcp-config" in cmd and "--mcp-config" in cmd
    assert cmd[cmd.index("--tools") + 1] == ""  # 내장 도구 비활성
    assert "mcp__lexguard__verify_citations" in cmd
    assert "law_qa/3" in cmd[cmd.index("--append-system-prompt") + 1]
    assert "--model" not in cmd


def test_baseline_command_has_no_mcp_tools():
    cmd = runner.build_command("질문", "baseline", None, "opus")
    assert "--mcp-config" not in cmd
    assert not any("lexguard" in part for part in cmd)
    assert cmd[cmd.index("--tools") + 1] == ""
    assert cmd[cmd.index("--model") + 1] == "opus"
    assert "citations" in cmd[cmd.index("--append-system-prompt") + 1]


def test_default_runner_disables_claude_md_loading(monkeypatch, tmp_path):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen.update(kwargs)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    runner.default_runner(["claude"], tmp_path, 5)
    assert seen["env"]["CLAUDE_CODE_DISABLE_CLAUDE_MDS"] == "1"
    assert seen["cwd"] == tmp_path


def test_run_saves_records_with_metadata(tmp_path):
    fake = FakeClaude([STREAM] * 4)
    result = run(tmp_path, fake)
    assert result.done == ["Q1", "Q2", "Q3", "Q4"] and result.remaining == 0
    rec = load_records(tmp_path, "system")["Q1"]
    assert rec.tool_calls == ["search_law", "verify_citations"]
    assert (rec.model, rec.claude_version, rec.prompt_version) == (
        "claude-sonnet-5-5", "2.1.test", "law_qa/3")  # fmt: skip
    assert rec.source == "claude-p" and rec.created


def test_runs_outside_the_project_directory(tmp_path):
    fake = FakeClaude([STREAM] * 4)
    run(tmp_path, fake, batch=1)
    cwd = fake.calls[0][1]
    assert PROJECT_ROOT not in [cwd, *cwd.parents]  # 프로젝트 CLAUDE.md가 섞이지 않게


def test_batch_limits_and_resume_skips_done(tmp_path):
    first = run(tmp_path, FakeClaude([STREAM] * 2), batch=2)
    assert first.done == ["Q1", "Q2"] and first.remaining == 2

    fake = FakeClaude([STREAM] * 2)
    second = run(tmp_path, fake)
    assert second.skipped == ["Q1", "Q2"]
    assert second.done == ["Q3", "Q4"]
    assert len(fake.calls) == 2  # 이미 있는 응답은 다시 실행하지 않는다


def test_rate_limit_stops_and_keeps_finished_work(tmp_path):
    result = run(tmp_path, FakeClaude([STREAM, LIMIT, STREAM, STREAM]))
    assert result.rate_limited is True
    assert result.done == ["Q1"] and result.remaining == 3
    assert set(load_records(tmp_path, "system")) == {"Q1"}


def test_errors_are_not_saved_so_resume_retries_them(tmp_path):
    outputs = [subprocess.TimeoutExpired("claude", 1), "garbage", STREAM, STREAM]
    result = run(tmp_path, FakeClaude(outputs))
    assert result.done == ["Q3", "Q4"]
    assert len(result.errors) == 2 and "시간 초과" in result.errors[0]
    assert result.remaining == 2
    assert set(load_records(tmp_path, "system")) == {"Q3", "Q4"}
