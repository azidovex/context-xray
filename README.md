<table>
  <tr>
    <td width="76" valign="middle" align="center" style="border:none;">
      <img src="assets/logo.svg" alt="context-xray logo" width="64" height="64">
    </td>
    <td valign="middle" style="border:none;">
      <h1 style="margin:0 0 4px 0;">context-xray</h1>
      <p style="margin:0 0 8px 0;"><strong>ncdu for your AI coding agent's context window. See what's eating your tokens in 1 second.</strong></p>
      <p style="margin:0;">
        <a href="https://github.com/azidovex/context-xray/actions/workflows/ci.yml"><img src="https://github.com/azidovex/context-xray/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
        <a href="https://pypi.org/project/context-xray/"><img src="assets/badges/pypi.svg" alt="PyPI v0.1.0"></a>
        <a href="https://pypi.org/project/context-xray/"><img src="assets/badges/python.svg" alt="Python 3.11+"></a>
        <a href="LICENSE"><img src="assets/badges/license.svg" alt="MIT License"></a>
      </p>
    </td>
  </tr>
</table>

Your AI coding session starts half-full before you type a single word.
Lockfiles, duplicated `CLAUDE.md`/`.cursorrules` instructions, and bloated MCP tool schemas silently eat your 200k window and burn quota.
`context-xray` shows you every token in 1 second — and fixes it in 1 command.

![context-xray terminal demo](assets/demo.gif)

## 5-Second Quickstart

Run directly with [`uvx`](https://docs.astral.sh/uv/) (no install) or install from PyPI:

```bash
# Try it right now on any repo
uvx context-xray scan

# Or install permanently
pip install context-xray
```

Inspect what is filling your context window, then generate optimized ignore files in one step:

```bash
context-xray scan             # visual breakdown, 128k/200k/1M gauges, top 10 hogs
context-xray fix              # dry-run .claudeignore / .cursorignore with projected savings
context-xray fix --apply      # write the ignore rules to disk
```

Use the [pre-commit hook](docs/ci-and-action.md#run-before-each-commit) to enforce context budgets before committing.

## What It Catches

| Area | What `context-xray` detects |
| :--- | :--- |
| **Always-Loaded AI Rules** | Audits `CLAUDE.md`, `AGENTS.md`, `.cursorrules`, `.cursor/rules/*.mdc`, `.github/copilot-instructions.md`, `.windsurfrules`, `GEMINI.md`, and `.clinerules` for >2,000-token bloat and duplicated instructions copied across tools. |
| **MCP Server Schema Overhead** | Parses `.mcp.json`, `mcp.json`, `.cursor/mcp.json`, `.vscode/mcp.json`, and `claude_desktop_config.json` to estimate tool-schema token tax — strictly redacting `env` values, headers, API keys, and URL credentials. |
| **Context Hogs & Waste** | Flags lockfiles (`uv.lock`, `package-lock.json`, `yarn.lock`, `pnpm-lock.yaml`, `Cargo.lock`, etc.), minified bundles (`*.min.js`, `*.js.map`), generated code (`*_pb2.py`, `*.pb.go`), and oversized data dumps (`>= 5k` tokens or `>= 25 KB`). |
| **PR Context-Budget Gates** | Enforces `--max-tokens`, `--max-rules-tokens`, and `--max-waste-pct` in CI (`check`), diffs token deltas against any git ref (`diff --fail-on-increase`), and posts sticky PR comments via the bundled GitHub Action. |

## Real Scan Example

Measured output from running `context-xray scan` on a real Python repository (`prompt-test`, 83 files, heuristic tokenizer):

```text
╭──────────────────────────────────────────────────────────────────────────────╮
│ context-xray  prompt-test  Health: 50/100 (D)                                │
│ Files: 83 scanned (3 skipped)  |  Total: 468,318 tokens  |  Size: 1.4 MB  |  │
│ Tokenizer: heuristic                                                         │
╰──────────────────────────────────────────────────────────────────────────────╯

Context Window Breakdown
■ Code: 152,173 (32.5%)   ■ Waste/Lockfiles: 271,268 (57.9%)   ■ Docs: 34,564 (7.4%)
■ Config: 6,439 (1.4%)    ■ Other/Data: 3,874 (0.8%)

                   Context Window Utilization
Model Window     Gauge                       Used         Status
▶ Claude (200k)  ████████████████████████  234.2%  +268,318 OVER
  GPT (128k)     ████████████████████████  365.9%  +340,318 OVER
  Gemini (1M)    ███████████░░░░░░░░░░░░░   46.8%   531,682 free

Top Context Hogs:
  #1  uv.lock                   Waste/Lockfiles  271,268 tokens (57.9%)  756.7 KB
  #2  tests/test_providers.py   Code               7,909 tokens  (1.7%)   24.8 KB
  #3  LOOPHOLES.md              Docs               7,621 tokens  (1.6%)   21.5 KB
```

Running `context-xray scan` on `context-xray` itself shows the same silent tax: `uv.lock` alone accounts for **127,662 of 169,399 tokens (75.4%)**. `context-xray fix --apply` drops the repo from **169,399 → 41,737 tokens** in one command.

---

<details>
<summary><strong>All CLI Commands &amp; Flags</strong></summary>

Global option: `context-xray --version` / `-V`

| Command | Purpose | Key Flags |
| :--- | :--- | :--- |
| `context-xray scan [PATH]` | Full context-window breakdown, model gauges, health score, and top hogs. | `-f, --format [table\|json\|markdown\|html]`, `-o, --output FILE`, `-n, --top INT` (1–100, default `10`), `-w, --window [128k\|200k\|1m]` (default `200k`), `--exact`, `--include-ignored` |
| `context-xray rules [PATH]` | Audit AI instruction files for bloat (>2,000 tokens) and cross-file duplicate lines. | `-f, --format [table\|json]`, `--include-ignored` |
| `context-xray mcp [PATH]` | Audit MCP configs and estimate tool-schema token overhead (secrets redacted). | `-f, --format [table\|json]`, `--include-ignored` |
| `context-xray fix [PATH]` | Generate `.claudeignore` / `.cursorignore` patterns with projected token savings. | `-t, --target [claude\|cursor\|both]` (default `both`), `--apply` (default is dry-run), `--include-ignored` |
| `context-xray check [PATH]` | Enforce token and waste budgets in CI (exits `1` on violation). | `--max-tokens INT`, `--max-rules-tokens INT`, `--max-waste-pct FLOAT`, `-f, --format [table\|json\|markdown]`, `--include-ignored` |
| `context-xray diff GIT_REF` | Compare context token usage against a git branch, tag, or commit SHA. | `-p, --path PATH`, `-f, --format [table\|markdown\|json]`, `--fail-on-increase`, `--include-ignored` |

See the full [CLI Reference](https://azidovex.github.io/context-xray/cli/) for examples and exit codes.

</details>

<details>
<summary><strong>GitHub Action (PR Context-Budget Gate)</strong></summary>

Drop the bundled composite action into `.github/workflows/context-xray.yml` to diff every pull request against the base branch, enforce budgets, and post a sticky PR comment:

```yaml
name: Context Budget
on:
  pull_request:

permissions:
  contents: read
  pull-requests: write

jobs:
  context-xray:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: azidovex/context-xray@v0
        with:
          max-tokens: "180000"
          max-rules-tokens: "4000"
          max-waste-pct: "10"
          fail-on-increase: "false"
          comment: "true"
```

Supported inputs: `path` (default `.`), `base-ref` (defaults to PR base branch), `max-tokens`, `max-rules-tokens`, `max-waste-pct`, `fail-on-increase` (default `false`), `comment` (default `true`), and `version` (empty installs latest from PyPI).

</details>

<details>
<summary><strong>Exact Tokenization &amp; Privacy Guarantees</strong></summary>

- **Fast zero-dependency default:** Uses a calibrated BPE-approximating heuristic (~3.7–4.0 chars/token on mixed code and prose) with binary sniffing and a **2 MiB per-file read cap** (larger files are extrapolated proportionally so 100 MB+ files never OOM).
- **Optional exact BPE counts:** Install the `exact` extra and pass `--exact` to count with `tiktoken` (`cl100k_base`):
  ```bash
  pip install "context-xray[exact]"
  context-xray scan --exact
  ```
- **100% local & offline:** Zero outbound network calls, zero telemetry, zero file uploads.
- **Read-only MCP auditing & strict redaction:** `context-xray` never executes commands found in MCP configs. `env` and `headers` values, API keys (`sk-*`, `ghp_*`, `AKIA*`, `AIza*`, `xox*`), Bearer/Basic headers, JWTs, URL credentials, and private key blocks are replaced with `[REDACTED]` before rendering any terminal, JSON, Markdown, or HTML report.

</details>

## Roadmap

Looking for a **good first issue**? These self-contained improvements are great places to start:

- [ ] **SARIF output format** for `check` and `scan` so budget violations appear inline in GitHub Code Scanning.
- [ ] **Interactive TUI navigator** (`ncdu`-style directory drill-down with keyboard navigation and live ignore toggling).
- [ ] **Expanded MCP server registry** with community-maintained tool counts and live schema introspection opt-in.
- [ ] **Config file support (`pyproject.toml` / `.context-xray.toml`)** for storing repo-level token budgets and custom ignore rules.
- [ ] **Per-directory breakdown view** (`--by-dir`) to spot heavy subdirectories in monorepos at a glance.

## Contributing & License

Contributions are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md) for `uv` setup, `ruff`, `mypy --strict`, and `pytest` instructions, and [SECURITY.md](SECURITY.md) for our privacy model and vulnerability reporting.

Full documentation is published at **[azidovex.github.io/context-xray](https://azidovex.github.io/context-xray)**.

Released under the [MIT License](LICENSE).
