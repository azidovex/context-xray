"""Rich terminal, JSON, Markdown, and standalone interactive HTML SVG treemap renderers."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from context_xray.config import WINDOW_NAMES
from context_xray.models import (
    DiffReport,
    FileCategory,
    IgnoreRecommendation,
    McpServerAudit,
    RuleFileAudit,
    ScanReport,
)
from context_xray.security import redact_data, redact_text

_CATEGORY_STYLES: dict[str, tuple[str, str, str]] = {
    "code": ("Code", "cyan", "#38bdf8"),
    "docs": ("Docs", "blue", "#60a5fa"),
    "config": ("Config", "magenta", "#c084fc"),
    "rules": ("AI Rules", "yellow", "#facc15"),
    "mcp": ("MCP Overhead", "bright_magenta", "#f472b6"),
    "waste": ("Waste/Lockfiles", "red", "#f87171"),
    "other": ("Other/Data", "white", "#94a3b8"),
}


def format_bytes(num_bytes: int) -> str:
    """Format a byte count into a compact human-readable string."""
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024.0 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return f"{num_bytes} B"


def format_tokens(tokens: int) -> str:
    """Format a token count cleanly with thousands separators."""
    return f"{tokens:,}"


def _grade_color(score: int) -> str:
    """Return a Rich color string for a health score."""
    if score >= 85:
        return "bold green"
    if score >= 65:
        return "bold yellow"
    return "bold red"


def _category_breakdown(report: ScanReport) -> list[tuple[str, int]]:
    """Return ordered (category_key, token_count) pairs with positive counts."""
    raw = [
        ("code", report.code_tokens),
        ("rules", report.rules_tokens),
        ("mcp", report.mcp_overhead_tokens),
        ("waste", report.waste_tokens),
        ("docs", report.docs_tokens),
        ("config", report.config_tokens),
        ("other", report.other_tokens),
    ]
    return [(k, v) for k, v in raw if v > 0]


def _build_heatmap_bar(report: ScanReport, width: int = 52) -> Text:
    """Build a proportional colored block heatmap bar representing token categories."""
    bar = Text()
    if report.total_tokens <= 0:
        bar.append("░" * width, style="dim")
        return bar

    breakdown = _category_breakdown(report)
    allocated = 0
    segments: list[tuple[str, int]] = []
    for idx, (cat_key, tokens) in enumerate(breakdown):
        if idx == len(breakdown) - 1:
            blocks = max(0, width - allocated)
        else:
            blocks = max(1, round((tokens / report.total_tokens) * width))
            blocks = min(blocks, max(0, width - allocated))
        allocated += blocks
        if blocks > 0:
            segments.append((cat_key, blocks))

    for cat_key, blocks in segments:
        _label, color, _hex = _CATEGORY_STYLES[cat_key]
        bar.append("█" * blocks, style=color)

    if allocated < width:
        bar.append("░" * (width - allocated), style="dim")
    return bar


def _build_window_gauge(usage_pct: float, width: int = 24) -> Text:
    """Render a compact horizontal utilization bar for a context window."""
    clamped = min(100.0, max(0.0, usage_pct))
    filled = round((clamped / 100.0) * width)
    empty = max(0, width - filled)

    if usage_pct >= 90.0:
        color = "red"
    elif usage_pct >= 60.0:
        color = "yellow"
    else:
        color = "green"

    gauge = Text()
    gauge.append("█" * filled, style=color)
    gauge.append("░" * empty, style="dim")
    return gauge


def render_rich_report(
    report: ScanReport,
    *,
    console: Console | None = None,
    window: str = "200k",
) -> None:
    """Render a full interactive-style terminal report using Rich.

    Args:
        report: Completed ``ScanReport``.
        console: Optional Rich ``Console`` instance.
        window: Built-in or custom context window to highlight.
    """
    out = console or Console()
    project_name = Path(report.root_path).name or report.root_path

    # Header summary panel
    header = Text()
    header.append("context-xray", style="bold cyan")
    header.append(f"  {project_name}  ", style="bold white")
    header.append(
        f"Health: {report.health_score}/100 ({report.health_grade})",
        style=_grade_color(report.health_score),
    )
    header.append(
        f"\nFiles: {report.total_files:,} scanned ({report.skipped_files:,} skipped)  |  "
        f"Total: {format_tokens(report.total_tokens)} tokens  |  "
        f"Size: {format_bytes(report.total_bytes)}  |  "
        f"Tokenizer: {report.tokenizer_backend}",
        style="dim",
    )
    out.print(Panel(header, border_style="cyan", expand=False))

    # Proportional colored block treemap / heatmap bar
    out.print("\n[bold]Context Window Breakdown[/bold]")
    out.print(_build_heatmap_bar(report, width=56))

    legend = Text()
    for cat_key, tokens in _category_breakdown(report):
        label, color, _hex = _CATEGORY_STYLES[cat_key]
        pct = (tokens / report.total_tokens) * 100.0 if report.total_tokens > 0 else 0.0
        legend.append("■ ", style=color)
        legend.append(f"{label}: ", style="bold")
        legend.append(f"{format_tokens(tokens)} ({pct:.1f}%)   ")
    out.print(legend)

    # Context Window Gauges
    preferred_model = WINDOW_NAMES.get(window, window)
    gauge_table = Table(title="Context Window Utilization", box=None, pad_edge=False)
    gauge_table.add_column("Model Window", style="bold")
    gauge_table.add_column("Gauge")
    gauge_table.add_column("Used", justify="right")
    gauge_table.add_column("Status", justify="right")

    for budget in report.budgets:
        is_selected = budget.model_name == preferred_model
        name_display = f"▶ {budget.model_name}" if is_selected else f"  {budget.model_name}"
        status = (
            f"[bold red]+{format_tokens(budget.overflow_tokens)} OVER[/bold red]"
            if budget.overflow_tokens > 0
            else f"[green]{format_tokens(budget.remaining_tokens)} free[/green]"
        )
        gauge_table.add_row(
            name_display,
            _build_window_gauge(budget.usage_pct),
            f"{budget.usage_pct:.1f}%",
            status,
        )
    out.print()
    out.print(gauge_table)

    # Top Context Hogs table
    if report.top_hogs:
        hogs_table = Table(title=f"Top {len(report.top_hogs)} Context Hogs", show_lines=False)
        hogs_table.add_column("#", justify="right", style="dim")
        hogs_table.add_column("File", style="white", overflow="fold")
        hogs_table.add_column("Category", style="bold")
        hogs_table.add_column("Tokens", justify="right", style="bold cyan")
        hogs_table.add_column("% Total", justify="right")
        hogs_table.add_column("Size", justify="right", style="dim")

        for idx, entry in enumerate(report.top_hogs, start=1):
            cat_key = entry.category.value if entry.category != FileCategory.DATA else "other"
            cat_label, cat_color, _hex = _CATEGORY_STYLES.get(
                cat_key, ("Other", "white", "#94a3b8")
            )
            pct = (entry.tokens / report.total_tokens) * 100.0 if report.total_tokens > 0 else 0.0
            trunc_mark = " *" if entry.truncated else ""
            hogs_table.add_row(
                str(idx),
                redact_text(entry.path),
                f"[{cat_color}]{cat_label}[/{cat_color}]",
                f"{format_tokens(entry.tokens)}{trunc_mark}",
                f"{pct:.1f}%",
                format_bytes(entry.size_bytes),
            )
        out.print()
        out.print(hogs_table)

    # AI Rules & MCP summary
    if report.rule_files or report.mcp_servers:
        out.print()
        if report.rule_files:
            bloated = sum(1 for r in report.rule_files if r.is_bloated)
            out.print(
                f"[bold yellow]AI Rules:[/bold yellow] {len(report.rule_files)} file(s), "
                f"{format_tokens(report.rules_tokens)} tokens"
                + (f", [red]{bloated} bloated (>2,000 tokens)[/red]" if bloated else "")
                + (
                    f", [yellow]{len(report.duplicate_rule_lines)} duplicate line(s)[/yellow]"
                    if report.duplicate_rule_lines
                    else ""
                )
            )
        if report.mcp_servers:
            out.print(
                f"[bold magenta]MCP Servers:[/bold magenta] {len(report.mcp_servers)} server(s), "
                f"~{format_tokens(report.mcp_overhead_tokens)} estimated schema tokens"
            )

    # Actionable fix hint
    if report.waste_tokens > 0:
        out.print(
            Panel(
                f"[bold red]{format_tokens(report.waste_tokens)} tokens "
                f"({report.waste_pct:.1f}%)[/bold red] are eaten by "
                f"{len(report.waste_items)} waste/lockfile/bloat file(s).\n"
                "Run [bold cyan]context-xray fix --apply[/bold cyan] to generate optimized "
                ".claudeignore / .cursorignore rules.",
                title="Actionable Savings",
                border_style="yellow",
                expand=False,
            )
        )


def render_rules_report(
    rule_files: list[RuleFileAudit],
    report: ScanReport,
    *,
    console: Console | None = None,
) -> None:
    """Render a dedicated AI rule files audit table."""
    out = console or Console()
    if not rule_files:
        out.print(
            "[dim]No AI rule files detected (CLAUDE.md, AGENTS.md, .cursorrules, etc.).[/dim]"
        )
        return

    table = Table(title="AI Rule Files Audit")
    table.add_column("File", style="white")
    table.add_column("Tool", style="cyan")
    table.add_column("Tokens", justify="right", style="bold")
    table.add_column("Lines", justify="right")
    table.add_column("Duplicates", justify="right")
    table.add_column("Status")

    for rule in rule_files:
        status = "[bold red]BLOATED[/bold red]" if rule.is_bloated else "[green]OK[/green]"
        table.add_row(
            redact_text(rule.path),
            rule.tool,
            format_tokens(rule.tokens),
            str(rule.lines),
            str(rule.duplicate_lines),
            status,
        )
    out.print(table)

    if report.duplicate_rule_lines:
        out.print("\n[bold yellow]Duplicate Instructions Across Rule Files:[/bold yellow]")
        for dup in report.duplicate_rule_lines[:15]:
            snippet = dup.line if len(dup.line) <= 90 else dup.line[:87] + "..."
            out.print(f"  • [dim]{', '.join(dup.files)}[/dim]: {redact_text(snippet)}")


def render_mcp_report(
    servers: list[McpServerAudit],
    *,
    console: Console | None = None,
) -> None:
    """Render a dedicated MCP servers audit table (with all secrets redacted)."""
    out = console or Console()
    if not servers:
        out.print("[dim]No MCP server configurations detected.[/dim]")
        return

    table = Table(title="MCP Server Context Overhead (Secrets Redacted)")
    table.add_column("Server", style="bold magenta")
    table.add_column("Config", style="dim")
    table.add_column("Transport")
    table.add_column("Est. Tools", justify="right")
    table.add_column("Est. Tokens", justify="right", style="bold cyan")
    table.add_column("Env Keys (Redacted)")

    for server in servers:
        env_display = ", ".join(server.env_keys) if server.env_keys else "-"
        table.add_row(
            redact_text(server.name),
            redact_text(server.config_path),
            server.transport,
            str(server.estimated_tools),
            format_tokens(server.estimated_tokens),
            env_display,
        )
    out.print(table)


def render_fix_report(
    recommendations: list[IgnoreRecommendation],
    *,
    console: Console | None = None,
) -> None:
    """Render ignore-file recommendations and projected token savings."""
    out = console or Console()
    for rec in recommendations:
        mode = "[bold green]APPLIED[/bold green]" if rec.applied else "[yellow]DRY RUN[/yellow]"
        if not rec.patterns_to_add:
            out.print(
                f"{mode} [bold]{rec.target_file}[/bold]: already up to date (0 new patterns)."
            )
            continue
        lines = [
            f"Target: [bold]{rec.target_file}[/bold] ({mode})",
            f"Projected savings: [bold green]{format_tokens(rec.tokens_saved)} tokens "
            f"({rec.savings_pct:.1f}%)[/bold green] "
            f"({format_tokens(rec.tokens_before)} → {format_tokens(rec.tokens_after)})",
            "Patterns to add:",
            *[f"  + {p}" for p in rec.patterns_to_add],
        ]
        out.print(Panel("\n".join(lines), border_style="green" if rec.applied else "yellow"))


def render_diff_report(diff: DiffReport, *, console: Console | None = None) -> None:
    """Render a Rich terminal diff report against a base git ref."""
    out = console or Console()
    sign = "+" if diff.total_tokens_delta > 0 else ""
    delta_color = "red" if diff.total_tokens_delta > 0 else "green"

    summary = (
        f"[bold]Base Ref:[/bold] {diff.base_ref}\n"
        f"[bold]Total Tokens:[/bold] {format_tokens(diff.total_tokens_before)} → "
        f"{format_tokens(diff.total_tokens_after)} "
        f"([{delta_color}]{sign}{format_tokens(diff.total_tokens_delta)} / "
        f"{sign}{diff.total_tokens_delta_pct:.1f}%[/{delta_color}])\n"
        f"[bold]AI Rules:[/bold] {format_tokens(diff.rules_tokens_before)} → "
        f"{format_tokens(diff.rules_tokens_after)} ({diff.rules_tokens_delta:+,})  |  "
        f"[bold]MCP Overhead:[/bold] {format_tokens(diff.mcp_tokens_before)} → "
        f"{format_tokens(diff.mcp_tokens_after)} ({diff.mcp_tokens_delta:+,})  |  "
        f"[bold]Health:[/bold] {diff.health_score_before} → {diff.health_score_after}"
    )
    out.print(Panel(summary, title="context-xray diff", border_style="cyan", expand=False))

    if diff.top_growing_files:
        table = Table(title="Top Growing Files")
        table.add_column("File", style="white")
        table.add_column("Status")
        table.add_column("Before", justify="right", style="dim")
        table.add_column("After", justify="right")
        table.add_column("Delta", justify="right", style="bold red")
        for item in diff.top_growing_files:
            table.add_row(
                redact_text(item.path),
                item.status,
                format_tokens(item.tokens_before),
                format_tokens(item.tokens_after),
                f"+{format_tokens(item.delta_tokens)}",
            )
        out.print(table)


def render_json_report(
    report: ScanReport | DiffReport | list[RuleFileAudit] | list[McpServerAudit],
) -> str:
    """Serialize any report model to pretty JSON with strict secret redaction."""
    payload: Any
    if isinstance(report, list):
        payload = [item.model_dump(mode="json") for item in report]
    else:
        payload = report.model_dump(mode="json")
    sanitized = redact_data(payload)
    return json.dumps(sanitized, indent=2)


def render_markdown_report(report: ScanReport) -> str:
    """Render a GitHub-flavored Markdown report suitable for PR comments."""
    project_name = redact_text(Path(report.root_path).name or report.root_path)
    lines: list[str] = [
        f"## 🔍 context-xray Report — `{project_name}`",
        "",
        f"**Health Score:** `{report.health_score}/100 ({report.health_grade})` | "
        f"**Total Tokens:** `{format_tokens(report.total_tokens)}` | "
        f"**Waste:** `{format_tokens(report.waste_tokens)} ({report.waste_pct:.1f}%)` | "
        f"**Files:** `{report.total_files:,}`",
        "",
        "### Context Window Utilization",
        "",
        "| Model Window | Used Tokens | Usage % | Status |",
        "| --- | ---: | ---: | --- |",
    ]
    for budget in report.budgets:
        status = (
            f"🔴 +{format_tokens(budget.overflow_tokens)} OVER"
            if budget.overflow_tokens > 0
            else f"🟢 {format_tokens(budget.remaining_tokens)} free"
        )
        lines.append(
            f"| {budget.model_name} | {format_tokens(budget.used_tokens)} | "
            f"{budget.usage_pct:.1f}% | {status} |"
        )

    if report.top_hogs:
        lines.extend(
            [
                "",
                f"### Top {len(report.top_hogs)} Context Hogs",
                "",
                "| # | File | Category | Tokens | % Total |",
                "| ---: | --- | --- | ---: | ---: |",
            ]
        )
        for idx, entry in enumerate(report.top_hogs, start=1):
            pct = (entry.tokens / report.total_tokens) * 100.0 if report.total_tokens > 0 else 0.0
            lines.append(
                f"| {idx} | `{redact_text(entry.path)}` | {entry.category.value} | "
                f"{format_tokens(entry.tokens)} | {pct:.1f}% |"
            )

    if report.waste_tokens > 0:
        lines.extend(
            [
                "",
                f"> 💡 **Tip:** Run `context-xray fix --apply` to reclaim up to "
                f"**{format_tokens(report.waste_tokens)} tokens ({report.waste_pct:.1f}%)**.",
            ]
        )

    return redact_text("\n".join(lines)) + "\n"


def render_markdown_diff(diff: DiffReport) -> str:
    """Render a GitHub-flavored Markdown PR comment for ``context-xray diff``."""
    sign = "+" if diff.total_tokens_delta > 0 else ""
    emoji = "📈" if diff.total_tokens_delta > 0 else "📉"
    delta_str = f"{sign}{format_tokens(diff.total_tokens_delta)}"
    pct_str = f"{sign}{diff.total_tokens_delta_pct:.1f}%"
    health_delta = diff.health_score_after - diff.health_score_before
    lines: list[str] = [
        f"## {emoji} context-xray Diff vs `{redact_text(diff.base_ref)}`",
        "",
        "| Metric | Before | After | Delta |",
        "| --- | ---: | ---: | ---: |",
        f"| **Total Tokens** | {format_tokens(diff.total_tokens_before)} | "
        f"{format_tokens(diff.total_tokens_after)} | **{delta_str} ({pct_str})** |",
        f"| AI Rules | {format_tokens(diff.rules_tokens_before)} | "
        f"{format_tokens(diff.rules_tokens_after)} | {diff.rules_tokens_delta:+,} |",
        f"| MCP Overhead | {format_tokens(diff.mcp_tokens_before)} | "
        f"{format_tokens(diff.mcp_tokens_after)} | {diff.mcp_tokens_delta:+,} |",
        f"| Waste / Lockfiles | {format_tokens(diff.waste_tokens_before)} | "
        f"{format_tokens(diff.waste_tokens_after)} | {diff.waste_tokens_delta:+,} |",
        f"| Health Score | {diff.health_score_before}/100 | "
        f"{diff.health_score_after}/100 | {health_delta:+d} |",
    ]

    if diff.top_growing_files:
        lines.extend(
            [
                "",
                "### Top Growing Files",
                "",
                "| File | Status | Before | After | Delta |",
                "| --- | --- | ---: | ---: | ---: |",
            ]
        )
        for item in diff.top_growing_files:
            lines.append(
                f"| `{redact_text(item.path)}` | {item.status} | "
                f"{format_tokens(item.tokens_before)} | "
                f"{format_tokens(item.tokens_after)} | +{format_tokens(item.delta_tokens)} |"
            )

    return redact_text("\n".join(lines)) + "\n"


def _layout_treemap_rects(
    items: list[tuple[str, str, int]],
    x: float,
    y: float,
    w: float,
    h: float,
) -> list[tuple[float, float, float, float, str, str, int]]:
    """Compute a clean recursive binary-partition treemap layout."""
    if not items or w <= 0 or h <= 0:
        return []
    if len(items) == 1:
        label, cat, val = items[0]
        return [(x, y, w, h, label, cat, val)]

    total = sum(v for _, _, v in items)
    if total <= 0:
        return []

    half = total / 2.0
    acc = 0
    split_idx = 1
    for i, (_lbl, _cat, val) in enumerate(items):
        acc += val
        if acc >= half and i > 0:
            split_idx = i
            break
        split_idx = i + 1
    if split_idx >= len(items):
        split_idx = len(items) - 1

    left_items = items[:split_idx]
    right_items = items[split_idx:]
    left_sum = sum(v for _, _, v in left_items)
    ratio = left_sum / total

    if w >= h:
        w1 = w * ratio
        return _layout_treemap_rects(left_items, x, y, w1, h) + _layout_treemap_rects(
            right_items, x + w1, y, w - w1, h
        )
    h1 = h * ratio
    return _layout_treemap_rects(left_items, x, y, w, h1) + _layout_treemap_rects(
        right_items, x, y + h1, w, h - h1
    )


def render_html_report(report: ScanReport) -> str:
    """Render a standalone, zero-CDN HTML report with an interactive SVG treemap.

    All dynamic content is strictly secret-redacted and escaped with ``html.escape``.
    """
    project_name = html.escape(redact_text(Path(report.root_path).name or report.root_path))

    # Build treemap items from top 60 files + MCP overhead block if present.
    treemap_items: list[tuple[str, str, int]] = []
    for entry in report.files[:60]:
        if entry.tokens <= 0:
            continue
        cat_key = entry.category.value if entry.category != FileCategory.DATA else "other"
        treemap_items.append((redact_text(entry.path), cat_key, entry.tokens))
    if report.mcp_overhead_tokens > 0:
        treemap_items.append(
            (
                f"MCP Tool Schemas ({len(report.mcp_servers)} servers)",
                "mcp",
                report.mcp_overhead_tokens,
            )
        )
    treemap_items.sort(key=lambda item: item[2], reverse=True)

    svg_w = 960.0
    svg_h = 420.0
    rects = _layout_treemap_rects(treemap_items, 0.0, 0.0, svg_w, svg_h)

    svg_parts: list[str] = []
    for rx, ry, rw, rh, label, cat_key, tokens in rects:
        _cat_name, _rich_color, hex_color = _CATEGORY_STYLES.get(
            cat_key, ("Other", "white", "#94a3b8")
        )
        pct = (tokens / report.total_tokens) * 100.0 if report.total_tokens > 0 else 0.0
        safe_cat = html.escape(_cat_name)
        tip = html.escape(f"{label} — {tokens:,} tokens ({pct:.1f}%) [{_cat_name}]")
        pad = 2.0
        bw = max(1.0, rw - pad)
        bh = max(1.0, rh - pad)
        text_svg = ""
        if bw > 70 and bh > 28:
            short = label.rsplit("/", 1)[-1]
            if len(short) > int(bw / 7.5):
                short = short[: max(3, int(bw / 7.5) - 1)] + "…"
            safe_short = html.escape(short)
            text_svg = (
                f'<text x="{rx + 7:.1f}" y="{ry + 18:.1f}" fill="#0f172a" '
                f'font-size="11" font-weight="600" pointer-events="none">{safe_short}</text>'
            )
            if bh > 42:
                text_svg += (
                    f'<text x="{rx + 7:.1f}" y="{ry + 33:.1f}" fill="#1e293b" '
                    f'font-size="10" pointer-events="none">{tokens:,} tok</text>'
                )
        svg_parts.append(
            f'<g class="tile" data-tip="{tip}" data-cat="{safe_cat}">'
            f'<rect x="{rx + 1:.1f}" y="{ry + 1:.1f}" width="{bw:.1f}" height="{bh:.1f}" '
            f'rx="4" fill="{hex_color}" fill-opacity="0.88" stroke="#0f172a" stroke-width="1.5">'
            f"<title>{tip}</title></rect>{text_svg}</g>"
        )

    budget_rows = []
    for b in report.budgets:
        bar_w = min(100.0, b.usage_pct)
        bar_color = (
            "#f87171" if b.usage_pct >= 90 else "#facc15" if b.usage_pct >= 60 else "#4ade80"
        )
        budget_rows.append(
            f"<tr><td>{html.escape(b.model_name)}</td>"
            f'<td><div class="bar-bg"><div class="bar-fill" '
            f'style="width:{bar_w:.1f}%;background:{bar_color}"></div></div></td>'
            f"<td class='num'>{b.usage_pct:.1f}%</td>"
            f"<td class='num'>{b.used_tokens:,} / {b.window_tokens:,}</td></tr>"
        )

    hog_rows = []
    for idx, entry in enumerate(report.top_hogs, start=1):
        pct = (entry.tokens / report.total_tokens) * 100.0 if report.total_tokens > 0 else 0.0
        hog_rows.append(
            f"<tr><td class='num'>{idx}</td>"
            f"<td><code>{html.escape(redact_text(entry.path))}</code></td>"
            f"<td>{html.escape(entry.category.value)}</td>"
            f"<td class='num'>{entry.tokens:,}</td>"
            f"<td class='num'>{pct:.1f}%</td>"
            f"<td class='num'>{html.escape(format_bytes(entry.size_bytes))}</td></tr>"
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>context-xray — {project_name}</title>
<style>
  :root {{ color-scheme: dark; }}
  body {{
    font-family: ui-sans-serif, system-ui, -apple-system, sans-serif;
    background: #0b1120; color: #e2e8f0; margin: 0; padding: 24px;
  }}
  .wrap {{ max-width: 1024px; margin: 0 auto; }}
  h1 {{ margin: 0 0 8px; font-size: 1.5rem; color: #38bdf8; }}
  .stats {{
    display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
    gap: 12px; margin: 16px 0 24px;
  }}
  .card {{
    background: #1e293b; border: 1px solid #334155;
    border-radius: 10px; padding: 14px 16px;
  }}
  .card .label {{
    font-size: 0.78rem; color: #94a3b8;
    text-transform: uppercase; letter-spacing: 0.05em;
  }}
  .card .val {{ font-size: 1.35rem; font-weight: 700; margin-top: 4px; }}
  .panel {{
    background: #1e293b; border: 1px solid #334155;
    border-radius: 10px; padding: 16px; margin-bottom: 20px;
  }}
  svg {{
    width: 100%; height: auto; display: block;
    border-radius: 6px; background: #0f172a;
  }}
  .tile:hover rect {{ fill-opacity: 1; stroke: #ffffff; }}
  #tooltip {{
    position: fixed; pointer-events: none; background: #0f172a; color: #f8fafc;
    border: 1px solid #475569; padding: 6px 10px; border-radius: 6px;
    font-size: 12px; display: none; z-index: 99;
  }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.9rem; }}
  th, td {{ padding: 8px 10px; border-bottom: 1px solid #334155; text-align: left; }}
  th {{ color: #94a3b8; font-weight: 600; }}
  .num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  .bar-bg {{
    width: 180px; height: 10px; background: #0f172a;
    border-radius: 5px; overflow: hidden;
  }}
  .bar-fill {{ height: 100%; }}
  code {{ color: #7dd3fc; font-size: 0.85rem; }}
</style>
</head>
<body>
<div class="wrap">
  <h1>context-xray — {project_name}</h1>
  <div class="stats">
    <div class="card">
      <div class="label">Health Score</div>
      <div class="val">{report.health_score}/100 ({html.escape(report.health_grade)})</div>
    </div>
    <div class="card">
      <div class="label">Total Tokens</div>
      <div class="val">{report.total_tokens:,}</div>
    </div>
    <div class="card">
      <div class="label">Waste Tokens</div>
      <div class="val">{report.waste_tokens:,} ({report.waste_pct:.1f}%)</div>
    </div>
    <div class="card">
      <div class="label">AI Rules / MCP</div>
      <div class="val">{report.rules_tokens:,} / {report.mcp_overhead_tokens:,}</div>
    </div>
  </div>
  <div class="panel">
    <h2>Interactive Token Treemap</h2>
    <svg viewBox="0 0 {int(svg_w)} {int(svg_h)}" role="img" aria-label="Context token treemap">
      {"".join(svg_parts)}
    </svg>
  </div>
  <div class="panel">
    <h2>Context Window Utilization</h2>
    <table>
      <thead>
        <tr>
          <th>Model</th><th>Usage</th><th class="num">%</th><th class="num">Tokens</th>
        </tr>
      </thead>
      <tbody>{"".join(budget_rows)}</tbody>
    </table>
  </div>
  <div class="panel">
    <h2>Top Context Hogs</h2>
    <table>
      <thead>
        <tr>
          <th class="num">#</th><th>File</th><th>Category</th>
          <th class="num">Tokens</th><th class="num">% Total</th><th class="num">Size</th>
        </tr>
      </thead>
      <tbody>{"".join(hog_rows)}</tbody>
    </table>
  </div>
</div>
<div id="tooltip"></div>
<script>
(() => {{
  const tip = document.getElementById("tooltip");
  document.querySelectorAll(".tile").forEach((el) => {{
    el.addEventListener("mousemove", (e) => {{
      tip.textContent = el.getAttribute("data-tip") || "";
      tip.style.display = "block";
      tip.style.left = (e.clientX + 14) + "px";
      tip.style.top = (e.clientY + 14) + "px";
    }});
    el.addEventListener("mouseleave", () => {{ tip.style.display = "none"; }});
  }});
}})();
</script>
</body>
</html>
"""
