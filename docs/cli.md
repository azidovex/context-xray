# CLI Reference

Global options:

```bash
context-xray --version   # or -V
context-xray --help
```

## Project settings

To share budget limits and ignore patterns, add `.context-xray.toml` to the directory you scan.

```toml
max_tokens = 60000
max_rules_tokens = 2000
max_waste_pct = 10.5
ignore = ["generated/", "*.snap"]

[windows]
deepseek-64k = 64000
```

Run `context-xray check` to enforce these limits. Each explicit flag overrides just its
own setting. For example, `context-xray check --max-waste-pct 0` keeps both token limits.
Token counts must be positive integers and percentages must be between 0 and 100.

Custom windows appear alongside the built-in windows. Highlight one with
`context-xray scan --window deepseek-64k`. Window names must start with an ASCII
letter or digit and can also contain dots, underscores and hyphens.
The scanner applies `ignore` patterns after the standard ignore files.
`--include-ignored` bypasses both.

If the dedicated file is absent, the CLI reads `[tool.context_xray]` in the scan
directory's `pyproject.toml`. Put the same settings there and use
`[tool.context_xray.windows]` for the window table.

## `scan`

Scan a directory and report token usage, category breakdown, LLM window gauges, health score, and top context hogs.

```bash
context-xray scan [PATH] [OPTIONS]
```

| Option | Default | Description |
| :--- | :--- | :--- |
| `-f, --format` | `table` | Output format: `table`, `json`, `markdown`, or `html`. |
| `-o, --output` | stdout | Write the rendered report to a file path. |
| `-n, --top` | `10` | Number of top context hogs to display (`1`–`100`). |
| `-w, --window` | `200k` | Highlight `128k`, `200k`, `1m`, or a configured window. |
| `--exact` | `false` | Use `tiktoken` (`cl100k_base`) when installed via `context-xray[exact]`. |
| `--include-ignored` | `false` | Include files ignored by `.gitignore`, `.claudeignore`, `.cursorignore`, or `.aiignore`. |

```bash
# Export a standalone HTML report
context-xray scan --format html --output report.html

# Inspect top 25 files with exact BPE tokenization
context-xray scan --top 25 --exact
```

## `rules`

Audit always-loaded AI instruction files for bloat (`> 2,000` tokens) and duplicated lines across files.

```bash
context-xray rules [PATH] [OPTIONS]
```

| Option | Default | Description |
| :--- | :--- | :--- |
| `-f, --format` | `table` | Output format: `table` or `json`. |
| `--include-ignored` | `false` | Include ignored directories. |

## `mcp`

Audit MCP server configuration files and estimate tool-schema token overhead with strict secret redaction.

```bash
context-xray mcp [PATH] [OPTIONS]
```

| Option | Default | Description |
| :--- | :--- | :--- |
| `-f, --format` | `table` | Output format: `table` or `json`. |
| `--include-ignored` | `false` | Include ignored directories. |

## `fix`

Generate optimized `.claudeignore` and/or `.cursorignore` patterns with exact projected token savings. Runs in **dry-run mode by default**.

```bash
context-xray fix [PATH] [OPTIONS]
```

| Option | Default | Description |
| :--- | :--- | :--- |
| `-t, --target` | `both` | Target ignore file(s): `claude`, `cursor`, or `both`. |
| `--apply` | `false` | Write recommended patterns to disk instead of dry-run preview. |
| `--include-ignored` | `false` | Include already-ignored files in the scan. |

## `check`

Enforce context-window budgets in CI. Exits with code `1` if any configured threshold is exceeded.

```bash
context-xray check [PATH] [OPTIONS]
```

| Option | Default | Description |
| :--- | :--- | :--- |
| `--max-tokens` | unset | Fail if total tokens exceed this budget. |
| `--max-rules-tokens` | unset | Fail if AI rule tokens exceed this budget. |
| `--max-waste-pct` | unset | Fail if waste percentage (`0`–`100`) exceeds this limit. |
| `-f, --format` | `table` | Output format: `table`, `json`, or `markdown`. |
| `--include-ignored` | `false` | Include ignored files. |

## `diff`

Compare context-window token usage against a git branch, tag, or commit SHA.

```bash
context-xray diff GIT_REF [OPTIONS]
```

| Option | Default | Description |
| :--- | :--- | :--- |
| `-p, --path` | `.` | Repository directory to diff. |
| `-f, --format` | `table` | Output format: `table`, `markdown`, or `json`. |
| `--fail-on-increase` | `false` | Exit with code `1` if total tokens increased vs `GIT_REF`. |
| `--include-ignored` | `false` | Include ignored files in both scans. |

## Exit Codes

| Code | Meaning |
| :--- | :--- |
| `0` | Success (all checks passed). |
| `1` | Budget violation (`check`) or token increase (`diff --fail-on-increase`). |
| `2` | Invalid settings, invalid path (`scan`) or git ref error (`diff`). |
