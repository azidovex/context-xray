"""Tests for git diffing, Rich/JSON/Markdown/HTML reporting, XSS/secret audits, and CLI."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from rich.console import Console
from typer.testing import CliRunner

from context_xray import __version__
from context_xray.cli import app
from context_xray.diff import GitDiffError, _run_git, diff_against_ref
from context_xray.fixer import build_ignore_recommendations
from context_xray.models import (
    ContextBudget,
    FileCategory,
    FileEntry,
    RuleFileAudit,
    ScanReport,
)
from context_xray.reporting import (
    format_bytes,
    format_tokens,
    render_diff_report,
    render_fix_report,
    render_html_report,
    render_json_report,
    render_markdown_diff,
    render_markdown_report,
    render_mcp_report,
    render_rich_report,
    render_rules_report,
)
from context_xray.scanner import scan_directory

runner = CliRunner()


def _init_git_repo(repo: Path) -> None:
    """Initialize a temporary git repository with a baseline commit."""
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=repo,
        check=True,
        capture_output=True,
    )

    (repo / "app.py").write_text("def greet() -> str:\n    return 'hi'\n", encoding="utf-8")
    (repo / "old.min.js").write_text("var x=1;function y(){return 2;}" * 30, encoding="utf-8")
    (repo / "CLAUDE.md").write_text("# Rules\nKeep code clean.\n", encoding="utf-8")

    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"],
        cwd=repo,
        check=True,
        capture_output=True,
    )


# ---------------------------------------------------------------------------
# diff.py tests
# ---------------------------------------------------------------------------


def test_diff_against_head_added_grown_removed_and_invalid_ref(tmp_path: Path) -> None:
    """diff_against_ref tracks added lockfiles, grown code, removed waste, and invalid refs."""
    _init_git_repo(tmp_path)

    # Modify working tree: add lockfile, grow app.py, remove old.min.js
    (tmp_path / "package-lock.json").write_text(
        '{"packages": {' + ", ".join(f'"p{i}": "1.0.{i}"' for i in range(80)) + "}}\n",
        encoding="utf-8",
    )
    (tmp_path / "app.py").write_text(
        "def greet() -> str:\n    return 'hello world'\n"
        + "\n".join(f"def helper_{i}(x: int) -> int:\n    return x + {i}\n" for i in range(15)),
        encoding="utf-8",
    )
    (tmp_path / "old.min.js").unlink()

    diff_report = diff_against_ref(tmp_path, "HEAD")
    assert diff_report.base_ref == "HEAD"
    assert diff_report.total_tokens_delta > 0
    assert diff_report.total_tokens_after > diff_report.total_tokens_before

    growing = {item.path: item for item in diff_report.top_growing_files}
    shrinking = {item.path: item for item in diff_report.top_shrinking_files}

    assert "package-lock.json" in growing
    assert growing["package-lock.json"].status == "added"
    assert "app.py" in growing
    assert growing["app.py"].status == "modified"
    assert "old.min.js" in shrinking
    assert shrinking["old.min.js"].status == "removed"

    with pytest.raises(GitDiffError, match="Invalid git ref"):
        diff_against_ref(tmp_path, "nonexistent-ref-does-not-exist")


def test_diff_worktree_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Falls back cleanly to detached git worktree when git archive fails."""
    _init_git_repo(tmp_path)
    (tmp_path / "extra.py").write_text("VALUE = 42\n", encoding="utf-8")

    real_run_git = _run_git

    def _fake_run_git(root: Path, args: list[str]) -> subprocess.CompletedProcess[bytes]:
        if args and args[0] == "archive":
            return subprocess.CompletedProcess(
                args=["git", *args], returncode=1, stdout=b"", stderr=b"archive disabled"
            )
        return real_run_git(root, args)

    monkeypatch.setattr("context_xray.diff._run_git", _fake_run_git)

    diff_report = diff_against_ref(tmp_path, "HEAD")
    assert any(item.path == "extra.py" for item in diff_report.top_growing_files)


# ---------------------------------------------------------------------------
# reporting.py tests (Rich, JSON, Markdown, HTML, XSS & secret audits)
# ---------------------------------------------------------------------------


def test_format_helpers_and_rich_renderers(tmp_path: Path) -> None:
    """Rich renderers handle populated and empty reports cleanly."""
    assert format_bytes(512) == "512 B"
    assert format_bytes(2048) == "2.0 KB"
    assert format_bytes(3 * 1024 * 1024) == "3.0 MB"
    assert format_bytes(2 * 1024 * 1024 * 1024) == "2.0 GB"
    assert format_tokens(123456) == "123,456"

    # Empty repo rendering
    empty_report = scan_directory(tmp_path)
    empty_console = Console(record=True, width=120)
    render_rich_report(empty_report, console=empty_console, window="128k")
    render_rules_report(empty_report.rule_files, empty_report, console=empty_console)
    render_mcp_report(empty_report.mcp_servers, console=empty_console)
    empty_out = empty_console.export_text()
    assert "No AI rule files detected" in empty_out
    assert "No MCP server configurations detected" in empty_out

    # Populated repo rendering
    (tmp_path / "main.py").write_text("print('hello')\n" * 20, encoding="utf-8")
    (tmp_path / "uv.lock").write_text("version = 1\n" * 60, encoding="utf-8")
    long_rule = (
        "Always verify every single edge case in unit tests before merging any pull request "
        "into the main branch."
    )
    (tmp_path / "CLAUDE.md").write_text(f"{long_rule}\n" * 5, encoding="utf-8")
    (tmp_path / "AGENTS.md").write_text(f"{long_rule}\n", encoding="utf-8")
    (tmp_path / ".mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "github": {
                        "command": "npx",
                        "args": ["@mcp/github"],
                        "env": {"GITHUB_TOKEN": "ghp_1234567890abcdefghijklmnopqrstuv"},
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    report = scan_directory(tmp_path)
    console = Console(record=True, width=120)
    render_rich_report(report, console=console, window="200k")
    render_rules_report(report.rule_files, report, console=console)
    render_mcp_report(report.mcp_servers, console=console)
    recs = build_ignore_recommendations(report, target="claude", apply=False)
    render_fix_report(recs, console=console)
    text_out = console.export_text()

    assert "context-xray" in text_out
    assert "Top" in text_out
    assert "Actionable Savings" in text_out
    assert "AI Rule Files Audit" in text_out
    assert "MCP Server Context Overhead" in text_out
    assert "DRY RUN" in text_out
    assert "ghp_1234567890abcdefghijklmnopqrstuv" not in text_out


def test_html_xss_escaping_and_zero_secret_leakage() -> None:
    """HTML, JSON, and Markdown outputs escape XSS payloads and redact all raw secrets."""
    xss_filename = "<script>alert(1)</script>_evil.py"
    xss_rule = '"><img src=x onerror=alert(2)>CLAUDE.md'
    secret_openai = "sk-1234567890abcdefghijklmnop"
    secret_github = "ghp_1234567890abcdefghijklmnopqrstuv"
    secret_path = f"notes_{secret_openai}_{secret_github}.md"

    report = ScanReport(
        root_path=f'/tmp/<script>alert("root")</script>_{secret_openai}',
        tokenizer_backend="heuristic",
        total_files=3,
        skipped_files=0,
        total_bytes=4096,
        total_tokens=150_000,
        code_tokens=90_000,
        docs_tokens=30_000,
        config_tokens=5_000,
        rules_tokens=15_000,
        mcp_overhead_tokens=5_000,
        waste_tokens=5_000,
        other_tokens=0,
        waste_pct=3.33,
        health_score=82,
        health_grade="B",
        budgets=[
            ContextBudget(
                model_name="GPT (128k)",
                window_tokens=128_000,
                used_tokens=150_000,
                usage_pct=117.19,
                remaining_tokens=0,
                overflow_tokens=22_000,
            ),
            ContextBudget(
                model_name="Claude (200k)",
                window_tokens=200_000,
                used_tokens=150_000,
                usage_pct=75.0,
                remaining_tokens=50_000,
                overflow_tokens=0,
            ),
        ],
        files=[
            FileEntry(
                path=xss_filename,
                size_bytes=2000,
                tokens=90_000,
                lines=100,
                category=FileCategory.CODE,
            ),
            FileEntry(
                path=xss_rule,
                size_bytes=1000,
                tokens=15_000,
                lines=50,
                category=FileCategory.RULES,
            ),
            FileEntry(
                path=secret_path,
                size_bytes=1096,
                tokens=30_000,
                lines=60,
                category=FileCategory.DOCS,
            ),
        ],
        rule_files=[
            RuleFileAudit(
                path=xss_rule,
                tool="Claude Code",
                tokens=15_000,
                lines=50,
                is_bloated=True,
            )
        ],
        mcp_servers=[],
        waste_items=[],
        top_hogs=[
            FileEntry(
                path=xss_filename,
                size_bytes=2000,
                tokens=90_000,
                lines=100,
                category=FileCategory.CODE,
            ),
            FileEntry(
                path=secret_path,
                size_bytes=1096,
                tokens=30_000,
                lines=60,
                category=FileCategory.DOCS,
            ),
        ],
    )

    html_out = render_html_report(report)
    md_out = render_markdown_report(report)
    json_out = render_json_report(report)

    # HTML structure & XSS escaping
    assert "<!DOCTYPE html>" in html_out
    assert "<svg" in html_out
    assert "<script>alert(1)</script>" not in html_out
    assert '<script>alert("root")</script>' not in html_out
    assert "<img src=x onerror=alert(2)>" not in html_out
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_out

    # Zero secret leakage across HTML, Markdown, and JSON
    for rendered in (html_out, md_out, json_out):
        assert secret_openai not in rendered
        assert secret_github not in rendered
        assert "[REDACTED]" in rendered


# ---------------------------------------------------------------------------
# cli.py tests via Typer CliRunner
# ---------------------------------------------------------------------------


def test_cli_version() -> None:
    """--version prints package version and exits 0."""
    res = runner.invoke(app, ["--version"])
    assert res.exit_code == 0
    assert f"context-xray {__version__}" in res.stdout


def test_cli_scan_all_formats_and_output_files(tmp_path: Path) -> None:
    """scan command supports table, json, markdown, html to stdout and --output files."""
    repo_dir = tmp_path / "repo"
    out_dir = tmp_path / "out"
    repo_dir.mkdir()
    (repo_dir / "hello.py").write_text("def hello() -> None:\n    pass\n", encoding="utf-8")
    (repo_dir / "package-lock.json").write_text('{"lockfileVersion": 3}\n' * 10, encoding="utf-8")

    # Table stdout + file
    res_table = runner.invoke(app, ["scan", str(repo_dir), "--window", "128k", "--top", "5"])
    assert res_table.exit_code == 0
    assert "context-xray" in res_table.stdout

    table_out = out_dir / "report.txt"
    res_table_file = runner.invoke(app, ["scan", str(repo_dir), "-o", str(table_out)])
    assert res_table_file.exit_code == 0
    assert table_out.is_file()

    # JSON stdout + file
    res_json = runner.invoke(app, ["scan", str(repo_dir), "--format", "json"])
    assert res_json.exit_code == 0
    parsed = json.loads(res_json.stdout)
    assert parsed["total_files"] == 2

    # Markdown stdout
    res_md = runner.invoke(app, ["scan", str(repo_dir), "--format", "markdown"])
    assert res_md.exit_code == 0
    assert "## 🔍 context-xray Report" in res_md.stdout

    # HTML file
    html_file = out_dir / "treemap.html"
    res_html = runner.invoke(
        app, ["scan", str(repo_dir), "--format", "html", "--output", str(html_file)]
    )
    assert res_html.exit_code == 0
    assert "<!DOCTYPE html>" in html_file.read_text(encoding="utf-8")

    # Non-existent directory -> exit code 2
    res_missing = runner.invoke(app, ["scan", str(repo_dir / "nope")])
    assert res_missing.exit_code == 2


def test_cli_rules_mcp_and_fix(tmp_path: Path) -> None:
    """rules, mcp, and fix subcommands work in table/json and dry-run/--apply modes."""
    (tmp_path / "CLAUDE.md").write_text("# Claude Rules\nUse pytest.\n", encoding="utf-8")
    (tmp_path / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"fetch": {"command": "npx", "args": ["@mcp/fetch"]}}}),
        encoding="utf-8",
    )
    (tmp_path / "yarn.lock").write_text("# yarn lockfile\n" * 40, encoding="utf-8")

    res_rules = runner.invoke(app, ["rules", str(tmp_path)])
    assert res_rules.exit_code == 0
    assert "CLAUDE.md" in res_rules.stdout

    res_rules_json = runner.invoke(app, ["rules", str(tmp_path), "--format", "json"])
    assert res_rules_json.exit_code == 0
    assert json.loads(res_rules_json.stdout)[0]["path"] == "CLAUDE.md"

    res_mcp = runner.invoke(app, ["mcp", str(tmp_path)])
    assert res_mcp.exit_code == 0
    assert "fetch" in res_mcp.stdout

    res_mcp_json = runner.invoke(app, ["mcp", str(tmp_path), "--format", "json"])
    assert res_mcp_json.exit_code == 0
    assert json.loads(res_mcp_json.stdout)[0]["name"] == "fetch"

    # fix dry-run
    res_fix_dry = runner.invoke(app, ["fix", str(tmp_path), "--target", "claude"])
    assert res_fix_dry.exit_code == 0
    assert "DRY RUN" in res_fix_dry.stdout
    assert not (tmp_path / ".claudeignore").exists()

    # fix --apply
    res_fix_apply = runner.invoke(app, ["fix", str(tmp_path), "--target", "claude", "--apply"])
    assert res_fix_apply.exit_code == 0
    assert "APPLIED" in res_fix_apply.stdout
    assert "yarn.lock" in (tmp_path / ".claudeignore").read_text(encoding="utf-8")

    # fix --apply again -> already up to date
    res_fix_again = runner.invoke(app, ["fix", str(tmp_path), "--target", "claude", "--apply"])
    assert res_fix_again.exit_code == 0
    assert "already up to date" in res_fix_again.stdout


def test_cli_check_pass_and_fail_budgets(tmp_path: Path) -> None:
    """check exits 0 when within budgets and exits 1 on each threshold violation."""
    (tmp_path / "CLAUDE.md").write_text("Rule line " * 40, encoding="utf-8")
    (tmp_path / "package-lock.json").write_text('{"a": 1}\n' * 100, encoding="utf-8")
    (tmp_path / "main.py").write_text("x = 1\n", encoding="utf-8")

    # Pass in table, json, and markdown formats
    res_pass = runner.invoke(
        app,
        [
            "check",
            str(tmp_path),
            "--max-tokens",
            "100000",
            "--max-rules-tokens",
            "10000",
            "--max-waste-pct",
            "99.0",
        ],
    )
    assert res_pass.exit_code == 0
    assert "PASS:" in res_pass.stdout

    res_pass_json = runner.invoke(
        app, ["check", str(tmp_path), "--max-tokens", "100000", "--format", "json"]
    )
    assert res_pass_json.exit_code == 0
    assert "total_tokens" in json.loads(res_pass_json.stdout)

    res_pass_md = runner.invoke(
        app, ["check", str(tmp_path), "--max-tokens", "100000", "--format", "markdown"]
    )
    assert res_pass_md.exit_code == 0
    assert "## 🔍 context-xray Report" in res_pass_md.stdout

    # Fail on --max-tokens
    res_fail_tok = runner.invoke(app, ["check", str(tmp_path), "--max-tokens", "1"])
    assert res_fail_tok.exit_code == 1

    # Fail on --max-rules-tokens
    res_fail_rules = runner.invoke(app, ["check", str(tmp_path), "--max-rules-tokens", "1"])
    assert res_fail_rules.exit_code == 1

    # Fail on --max-waste-pct
    res_fail_waste = runner.invoke(app, ["check", str(tmp_path), "--max-waste-pct", "0.1"])
    assert res_fail_waste.exit_code == 1


def test_project_budgets_and_cli_overrides(tmp_path: Path) -> None:
    (tmp_path / "CLAUDE.md").write_text("Rule line " * 40, encoding="utf-8")
    (tmp_path / "yarn.lock").write_text("version = 1\n" * 50, encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        "[tool.context_xray]\nmax_tokens = 5\nmax_rules_tokens = 1\nmax_waste_pct = 0\n",
        encoding="utf-8",
    )
    args = ["check", str(tmp_path), "--format", "json"]
    failed = runner.invoke(app, args)
    assert failed.exit_code == 1
    assert all(
        flag in failed.stderr for flag in ("--max-tokens", "--max-rules-tokens", "--max-waste-pct")
    )

    overrides = ["--max-tokens", "5000", "--max-rules-tokens", "5000"]
    partial = runner.invoke(app, [*args, *overrides])
    assert partial.exit_code == 1
    assert "--max-waste-pct" in partial.stderr and "--max-tokens" not in partial.stderr
    assert runner.invoke(app, [*args, *overrides, "--max-waste-pct", "100"]).exit_code == 0

    # The dedicated file replaces project settings. An explicit zero still wins.
    (tmp_path / ".context-xray.toml").write_text("max_waste_pct = 100\n", encoding="utf-8")
    assert runner.invoke(app, args).exit_code == 0
    assert runner.invoke(app, [*args, "--max-waste-pct", "0"]).exit_code == 1


def test_custom_window_and_ignore_patterns(tmp_path: Path) -> None:
    (tmp_path / ".context-xray.toml").write_text(
        'ignore = ["generated.py"]\n[windows]\ndeepseek-64k = 64000\n', encoding="utf-8"
    )
    (tmp_path / "generated.py").write_text("x = 1\n", encoding="utf-8")
    report = scan_directory(tmp_path)
    assert "generated.py" not in {entry.path for entry in report.files}
    windows = {b.model_name: b.window_tokens for b in report.budgets}
    assert windows["deepseek-64k"] == 64000
    assert windows["Claude (200k)"] == 200000

    args = ["scan", str(tmp_path), "--window"]
    table = runner.invoke(app, [*args, "deepseek-64k"])
    assert table.exit_code == 0
    assert "▶ deepseek-64k" in table.stdout
    assert runner.invoke(app, [*args, "unknown"]).exit_code == 2
    full = runner.invoke(app, [*args, "128k", "--include-ignored", "-f", "json"])
    assert "generated.py" in {entry["path"] for entry in json.loads(full.stdout)["files"]}


@pytest.mark.parametrize(
    "content",
    [
        "max_tokens = [",
        "max_tokens = false",
        "max_waste_pct = 101",
        "windows.small = 0",
        'max_tokens = "sensitive-value"',
    ],
)
def test_bad_project_config_exits_without_printing_values(tmp_path: Path, content: str) -> None:
    (tmp_path / ".context-xray.toml").write_text(content, encoding="utf-8")
    result = runner.invoke(app, ["check", str(tmp_path)])
    assert result.exit_code == 2
    assert ".context-xray.toml" in result.stderr
    assert "sensitive-value" not in result.stderr


def test_cli_diff_formats_and_fail_on_increase(tmp_path: Path) -> None:
    """diff CLI renders table/markdown/json, supports --fail-on-increase, handles bad refs."""
    _init_git_repo(tmp_path)

    # No changes yet -> --fail-on-increase should pass (exit 0)
    res_clean = runner.invoke(app, ["diff", "HEAD", "--path", str(tmp_path), "--fail-on-increase"])
    assert res_clean.exit_code == 0

    # Add content to increase tokens
    (tmp_path / "new_feature.py").write_text(
        "\n".join(f"def fn_{i}() -> int:\n    return {i}\n" for i in range(25)),
        encoding="utf-8",
    )

    res_table = runner.invoke(app, ["diff", "HEAD", "--path", str(tmp_path)])
    assert res_table.exit_code == 0
    assert "context-xray diff" in res_table.stdout

    res_md = runner.invoke(app, ["diff", "HEAD", "--path", str(tmp_path), "--format", "markdown"])
    assert res_md.exit_code == 0
    assert "context-xray Diff vs `HEAD`" in res_md.stdout

    res_json = runner.invoke(app, ["diff", "HEAD", "--path", str(tmp_path), "--format", "json"])
    assert res_json.exit_code == 0
    assert json.loads(res_json.stdout)["total_tokens_delta"] > 0

    res_fail = runner.invoke(app, ["diff", "HEAD", "--path", str(tmp_path), "--fail-on-increase"])
    assert res_fail.exit_code == 1

    # Direct render_diff_report and render_markdown_diff check
    diff_obj = diff_against_ref(tmp_path, "HEAD")
    rec_console = Console(record=True, width=120)
    render_diff_report(diff_obj, console=rec_console)
    assert "Top Growing Files" in rec_console.export_text()
    assert "new_feature.py" in render_markdown_diff(diff_obj)

    # Invalid ref -> exit 2
    res_bad_ref = runner.invoke(app, ["diff", "invalid-ref-xyz", "--path", str(tmp_path)])
    assert res_bad_ref.exit_code == 2
