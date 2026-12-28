"""Typer CLI entrypoint for context-xray."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

import typer
from rich.console import Console

from context_xray import __version__
from context_xray.config import WINDOW_NAMES, ConfigError, ProjectConfig, load_config
from context_xray.diff import GitDiffError, diff_against_ref
from context_xray.fixer import FixTarget, build_ignore_recommendations
from context_xray.reporting import (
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

app = typer.Typer(
    name="context-xray",
    help=(
        "ncdu for your AI coding agent's context window. See what's eating your tokens in 1 second."
    ),
    no_args_is_help=True,
    add_completion=False,
)

ScanFormat = Literal["table", "json", "markdown", "html"]
SimpleFormat = Literal["table", "json"]
CheckFormat = Literal["table", "json", "markdown"]
DiffFormat = Literal["table", "markdown", "json"]

_console = Console()
_err_console = Console(stderr=True)


def _project_config(path: Path) -> ProjectConfig:
    try:
        return load_config(path)
    except ConfigError as exc:
        raise typer.BadParameter(str(exc)) from exc


def _version_callback(value: bool) -> None:
    """Print version and exit when --version is passed."""
    if value:
        typer.echo(f"context-xray {__version__}")
        raise typer.Exit(code=0)


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-V",
            callback=_version_callback,
            is_eager=True,
            help="Show version and exit.",
        ),
    ] = False,
) -> None:
    """context-xray: inspect, audit, and optimize your AI coding agent's context window."""


def _write_or_echo(content: str, output: Path | None) -> None:
    """Write rendered output to a file if ``output`` is set, otherwise print to stdout."""
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(content, encoding="utf-8")
        _console.print(f"[green]Wrote report to {output}[/green]")
    else:
        typer.echo(content, nl=False)


@app.command()
def scan(
    path: Annotated[
        Path,
        typer.Argument(help="Directory to scan."),
    ] = Path("."),
    format: Annotated[
        ScanFormat,
        typer.Option("--format", "-f", help="Output format: table, json, markdown, or html."),
    ] = "table",
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Write report output to a file path."),
    ] = None,
    top: Annotated[
        int,
        typer.Option("--top", "-n", min=1, max=100, help="Number of top context hogs to show."),
    ] = 10,
    include_ignored: Annotated[
        bool,
        typer.Option("--include-ignored", help="Include files ignored by .gitignore / AI ignores."),
    ] = False,
    window: Annotated[
        str,
        typer.Option("--window", "-w", help="Highlight 128k, 200k, 1m, or a configured window."),
    ] = "200k",
    exact: Annotated[
        bool,
        typer.Option("--exact", help="Use tiktoken exact tokenizer when installed."),
    ] = False,
) -> None:
    """Scan a directory and show what is consuming your AI context window."""
    config = _project_config(path)
    if window not in config.windows and window not in WINDOW_NAMES:
        raise typer.BadParameter("Unknown context window", param_hint="--window")
    try:
        report = scan_directory(
            path,
            config=config,
            include_ignored=include_ignored,
            top_n=top,
            use_exact=exact,
        )
    except FileNotFoundError as exc:
        _err_console.print(f"[bold red]Error:[/bold red] {exc}")
        raise typer.Exit(code=2) from exc

    if format == "json":
        _write_or_echo(render_json_report(report) + "\n", output)
    elif format == "markdown":
        _write_or_echo(render_markdown_report(report), output)
    elif format == "html":
        _write_or_echo(render_html_report(report), output)
    else:
        if output is not None:
            record_console = Console(record=True, width=100)
            render_rich_report(report, console=record_console, window=window)
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(record_console.export_text(), encoding="utf-8")
            _console.print(f"[green]Wrote table report to {output}[/green]")
        else:
            render_rich_report(report, console=_console, window=window)


@app.command()
def rules(
    path: Annotated[Path, typer.Argument(help="Directory to audit for AI rule files.")] = Path("."),
    format: Annotated[
        SimpleFormat,
        typer.Option("--format", "-f", help="Output format: table or json."),
    ] = "table",
    include_ignored: Annotated[
        bool,
        typer.Option("--include-ignored", help="Include ignored directories."),
    ] = False,
) -> None:
    """Audit AI rule files (CLAUDE.md, AGENTS.md, .cursorrules, etc.) for bloat & duplicates."""
    report = scan_directory(path, include_ignored=include_ignored, config=_project_config(path))
    if format == "json":
        typer.echo(render_json_report(report.rule_files))
    else:
        render_rules_report(report.rule_files, report, console=_console)


@app.command()
def mcp(
    path: Annotated[Path, typer.Argument(help="Directory to audit for MCP configs.")] = Path("."),
    format: Annotated[
        SimpleFormat,
        typer.Option("--format", "-f", help="Output format: table or json."),
    ] = "table",
    include_ignored: Annotated[
        bool,
        typer.Option("--include-ignored", help="Include ignored directories."),
    ] = False,
) -> None:
    """Audit MCP server configurations and estimate tool-schema token overhead."""
    report = scan_directory(path, include_ignored=include_ignored, config=_project_config(path))
    if format == "json":
        typer.echo(render_json_report(report.mcp_servers))
    else:
        render_mcp_report(report.mcp_servers, console=_console)


@app.command()
def fix(
    path: Annotated[Path, typer.Argument(help="Directory to optimize.")] = Path("."),
    target: Annotated[
        FixTarget,
        typer.Option("--target", "-t", help="Ignore file target: claude, cursor, or both."),
    ] = "both",
    apply: Annotated[
        bool,
        typer.Option("--apply", help="Write recommended patterns to disk (default is dry-run)."),
    ] = False,
    include_ignored: Annotated[
        bool,
        typer.Option("--include-ignored", help="Include already-ignored files in scan."),
    ] = False,
) -> None:
    """Generate optimized .claudeignore / .cursorignore files with exact token savings."""
    report = scan_directory(path, include_ignored=include_ignored, config=_project_config(path))
    recommendations = build_ignore_recommendations(report, target=target, apply=apply)
    render_fix_report(recommendations, console=_console)


@app.command()
def check(
    path: Annotated[Path, typer.Argument(help="Directory to check against budgets.")] = Path("."),
    max_tokens: Annotated[
        int | None,
        typer.Option("--max-tokens", min=1, help="Fail if total tokens exceed this budget."),
    ] = None,
    max_rules_tokens: Annotated[
        int | None,
        typer.Option("--max-rules-tokens", min=1, help="Fail if AI rule tokens exceed budget."),
    ] = None,
    max_waste_pct: Annotated[
        float | None,
        typer.Option("--max-waste-pct", min=0.0, max=100.0, help="Fail if waste % exceeds limit."),
    ] = None,
    format: Annotated[
        CheckFormat,
        typer.Option("--format", "-f", help="Output format: table, json, or markdown."),
    ] = "table",
    include_ignored: Annotated[
        bool,
        typer.Option("--include-ignored", help="Include ignored files."),
    ] = False,
) -> None:
    """Enforce context-window budgets in CI (exits non-zero on violation)."""
    config = _project_config(path)
    report = scan_directory(path, include_ignored=include_ignored, config=config)
    if max_tokens is None:
        max_tokens = config.max_tokens
    if max_rules_tokens is None:
        max_rules_tokens = config.max_rules_tokens
    if max_waste_pct is None:
        max_waste_pct = config.max_waste_pct

    violations: list[str] = []
    if max_tokens is not None and report.total_tokens > max_tokens:
        violations.append(
            f"Total tokens ({report.total_tokens:,}) exceeded --max-tokens ({max_tokens:,})."
        )
    if max_rules_tokens is not None and report.rules_tokens > max_rules_tokens:
        violations.append(
            f"AI rules tokens ({report.rules_tokens:,}) exceeded "
            f"--max-rules-tokens ({max_rules_tokens:,})."
        )
    if max_waste_pct is not None and report.waste_pct > max_waste_pct:
        violations.append(
            f"Waste percentage ({report.waste_pct:.1f}%) exceeded "
            f"--max-waste-pct ({max_waste_pct:.1f}%)."
        )

    if format == "json":
        typer.echo(render_json_report(report))
    elif format == "markdown":
        typer.echo(render_markdown_report(report), nl=False)
    else:
        render_rich_report(report, console=_console)

    if violations:
        for violation in violations:
            _err_console.print(f"[bold red]FAIL:[/bold red] {violation}")
        raise typer.Exit(code=1)

    if format == "table":
        _console.print("[bold green]PASS:[/bold green] All context budget checks passed.")


@app.command()
def diff(
    git_ref: Annotated[
        str,
        typer.Argument(help="Git ref (branch, tag, or SHA) to compare against."),
    ],
    path: Annotated[
        Path,
        typer.Option("--path", "-p", help="Repository directory to diff."),
    ] = Path("."),
    format: Annotated[
        DiffFormat,
        typer.Option("--format", "-f", help="Output format: table, markdown, or json."),
    ] = "table",
    fail_on_increase: Annotated[
        bool,
        typer.Option("--fail-on-increase", help="Exit with code 1 if total tokens increased."),
    ] = False,
    include_ignored: Annotated[
        bool,
        typer.Option("--include-ignored", help="Include ignored files in both scans."),
    ] = False,
) -> None:
    """Compare context-window token usage against a git ref."""
    try:
        diff_report = diff_against_ref(path, git_ref, include_ignored=include_ignored)
    except (GitDiffError, ConfigError) as exc:
        _err_console.print(f"[bold red]Error:[/bold red] {exc}")
        raise typer.Exit(code=2) from exc

    if format == "json":
        typer.echo(render_json_report(diff_report))
    elif format == "markdown":
        typer.echo(render_markdown_diff(diff_report), nl=False)
    else:
        render_diff_report(diff_report, console=_console)

    if fail_on_increase and diff_report.total_tokens_delta > 0:
        _err_console.print(
            f"[bold red]FAIL:[/bold red] Context tokens increased by "
            f"+{diff_report.total_tokens_delta:,} vs {git_ref}."
        )
        raise typer.Exit(code=1)
