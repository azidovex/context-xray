"""Directory scanner, AI rule auditor, MCP config auditor, and health scorer."""

from __future__ import annotations

import fnmatch
import json
import os
from collections import defaultdict
from pathlib import Path
from typing import Any

from context_xray.config import MODEL_WINDOWS, ProjectConfig, load_config
from context_xray.models import (
    ContextBudget,
    DuplicateRuleLine,
    FileCategory,
    FileEntry,
    McpServerAudit,
    RuleFileAudit,
    ScanReport,
    WasteItem,
)
from context_xray.security import redact_text, redact_url
from context_xray.tokenizer import get_tokenizer_backend, inspect_file

# Directories always skipped because they are VCS internals.
_ALWAYS_SKIP_DIRS: frozenset[str] = frozenset({".git"})

# Directories skipped by default unless --include-ignored is specified.
DEFAULT_SKIP_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".nox",
        "dist",
        "build",
        ".next",
        ".nuxt",
        "target",
        ".gradle",
        ".idea",
    }
)

IGNORE_FILENAMES: tuple[str, ...] = (
    ".gitignore",
    ".cursorignore",
    ".claudeignore",
    ".aiignore",
)

# Exact basename -> AI tool label for rule files.
_RULE_BASENAMES: dict[str, str] = {
    "claude.md": "Claude Code",
    "agents.md": "Agents",
    ".cursorrules": "Cursor",
    ".windsurfrules": "Windsurf",
    "gemini.md": "Gemini",
    ".clinerules": "Cline",
}

# Relative POSIX paths for MCP config files.
_MCP_CONFIG_PATHS: frozenset[str] = frozenset(
    {
        ".mcp.json",
        "mcp.json",
        ".cursor/mcp.json",
        ".vscode/mcp.json",
        "claude_desktop_config.json",
    }
)

# Known lockfiles that bloat AI context windows without adding semantic value.
_LOCKFILES: frozenset[str] = frozenset(
    {
        "uv.lock",
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "cargo.lock",
        "poetry.lock",
        "pipfile.lock",
        "composer.lock",
        "gemfile.lock",
        "bun.lock",
        "bun.lockb",
        "flake.lock",
    }
)

_MINIFIED_SUFFIXES: tuple[str, ...] = (
    ".min.js",
    ".min.css",
    ".bundle.js",
    ".chunk.js",
    ".js.map",
    ".css.map",
)

_LARGE_DATA_EXTS: frozenset[str] = frozenset(
    {".json", ".csv", ".tsv", ".sql", ".svg", ".xml", ".ndjson", ".jsonl"}
)

_CODE_EXTS: frozenset[str] = frozenset(
    {
        ".py",
        ".pyi",
        ".js",
        ".jsx",
        ".ts",
        ".tsx",
        ".mjs",
        ".cjs",
        ".go",
        ".rs",
        ".java",
        ".kt",
        ".kts",
        ".c",
        ".h",
        ".cpp",
        ".hpp",
        ".cc",
        ".cs",
        ".rb",
        ".php",
        ".swift",
        ".scala",
        ".sh",
        ".bash",
        ".zsh",
        ".fish",
        ".ps1",
        ".lua",
        ".r",
        ".dart",
        ".ex",
        ".exs",
        ".erl",
        ".hs",
        ".ml",
        ".mli",
        ".zig",
        ".vue",
        ".svelte",
        ".astro",
        ".html",
        ".css",
        ".scss",
        ".sass",
        ".less",
        ".graphql",
        ".gql",
        ".proto",
        ".tf",
        ".hcl",
    }
)

_DOCS_EXTS: frozenset[str] = frozenset({".md", ".mdx", ".rst", ".txt", ".adoc", ".org"})

_CONFIG_EXTS: frozenset[str] = frozenset(
    {".toml", ".yaml", ".yml", ".ini", ".cfg", ".conf", ".env", ".properties", ".editorconfig"}
)

# Heuristic tool count and schema token overhead for popular MCP servers.
_KNOWN_MCP_PROFILES: dict[str, tuple[int, int]] = {
    "github": (26, 5200),
    "filesystem": (11, 2200),
    "postgres": (8, 1800),
    "postgresql": (8, 1800),
    "sqlite": (8, 1800),
    "playwright": (22, 4800),
    "puppeteer": (18, 4000),
    "browser": (20, 4400),
    "slack": (15, 3200),
    "linear": (18, 3800),
    "jira": (18, 3800),
    "memory": (9, 1900),
    "fetch": (4, 900),
    "brave": (4, 900),
    "sentry": (14, 3000),
    "notion": (16, 3400),
    "docker": (12, 2500),
    "kubernetes": (16, 3500),
    "stripe": (16, 3400),
    "supabase": (18, 3800),
    "firebase": (20, 4200),
    "cloudflare": (16, 3400),
    "git": (12, 2400),
    "context7": (4, 900),
}

_DEFAULT_MCP_TOOLS = 8
_DEFAULT_MCP_TOKENS_PER_TOOL = 210
_BLOATED_RULE_THRESHOLD = 2000
_LARGE_DATA_TOKEN_THRESHOLD = 5000
_LARGE_DATA_BYTE_THRESHOLD = 25_000


class _IgnoreMatcher:
    """Lightweight gitignore-style pattern matcher for root ignore files."""

    def __init__(self, patterns: list[str]) -> None:
        self._rules: list[tuple[bool, bool, str]] = []
        for raw in patterns:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            negated = line.startswith("!")
            if negated:
                line = line[1:].strip()
            if not line:
                continue
            dir_only = line.endswith("/")
            if dir_only:
                line = line.rstrip("/")
            line = line.lstrip("/")
            if line:
                self._rules.append((negated, dir_only, line))

    @classmethod
    def from_root(cls, root: Path, config: ProjectConfig) -> _IgnoreMatcher:
        """Load ignore patterns from standard ignore files in ``root``."""
        patterns: list[str] = []
        for filename in IGNORE_FILENAMES:
            ignore_path = root / filename
            if ignore_path.is_file():
                try:
                    content = ignore_path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                patterns.extend(content.splitlines())
        return cls(patterns + config.ignore)

    def is_ignored(self, rel_posix: str, *, is_dir: bool = False) -> bool:
        """Return True if ``rel_posix`` matches the loaded ignore rules."""
        if not self._rules:
            return False

        ignored = False
        basename = rel_posix.rsplit("/", 1)[-1]
        parts = rel_posix.split("/")

        for negated, dir_only, pattern in self._rules:
            if dir_only and not is_dir:
                # Directory rule still ignores files nested inside matching directories.
                matched = any(fnmatch.fnmatch(part, pattern) for part in parts[:-1])
                if not matched and "/" in pattern:
                    matched = rel_posix.startswith(pattern + "/")
            elif "/" in pattern:
                matched = fnmatch.fnmatch(rel_posix, pattern) or (
                    is_dir and fnmatch.fnmatch(rel_posix + "/", pattern + "/")
                )
            else:
                matched = fnmatch.fnmatch(basename, pattern) or fnmatch.fnmatch(rel_posix, pattern)

            if matched:
                ignored = not negated

        return ignored


def _detect_rule_tool(rel_posix: str) -> str | None:
    """Return the AI tool name if ``rel_posix`` is an AI coding agent rule file."""
    lower = rel_posix.lower()
    basename = lower.rsplit("/", 1)[-1]

    if basename in _RULE_BASENAMES:
        return _RULE_BASENAMES[basename]
    if lower == ".github/copilot-instructions.md":
        return "GitHub Copilot"
    if lower.startswith(".cursor/rules/") and lower.endswith(".mdc"):
        return "Cursor"
    return None


def _is_mcp_config(rel_posix: str) -> bool:
    """Return True if ``rel_posix`` is a recognized MCP configuration file."""
    lower = rel_posix.lower()
    return lower in _MCP_CONFIG_PATHS or lower.endswith("/mcp.json")


def _detect_waste(
    rel_posix: str,
    tokens: int,
    size_bytes: int,
) -> tuple[str, str, str] | None:
    """Detect if a file is a context hog / waste item.

    Returns:
        Tuple of ``(waste_type, suggested_pattern, reason)`` or ``None``.
    """
    lower = rel_posix.lower()
    basename = lower.rsplit("/", 1)[-1]

    if basename in _LOCKFILES:
        return (
            "lockfile",
            basename,
            f"Dependency lockfile ({basename}) adds noise without helping code reasoning.",
        )

    for suffix in _MINIFIED_SUFFIXES:
        if lower.endswith(suffix):
            return (
                "minified",
                f"*{suffix}",
                f"Minified/bundled asset ({suffix}) burns tokens with unreadable output.",
            )

    if (
        lower.endswith("_pb2.py")
        or lower.endswith(".pb.go")
        or ".generated." in basename
        or lower.endswith(".g.dart")
    ):
        ext_pattern = "*_pb2.py" if lower.endswith("_pb2.py") else rel_posix
        return (
            "generated",
            ext_pattern,
            "Auto-generated source file inflates context window.",
        )

    ext = Path(lower).suffix
    if ext in _LARGE_DATA_EXTS and (
        tokens >= _LARGE_DATA_TOKEN_THRESHOLD or size_bytes >= _LARGE_DATA_BYTE_THRESHOLD
    ):
        return (
            "large-data",
            rel_posix,
            f"Large {ext.lstrip('.').upper()} data file ({tokens:,} tokens) hogs context.",
        )

    return None


def _classify_regular_file(rel_posix: str) -> FileCategory:
    """Classify a non-rule, non-MCP, non-waste file into a context category."""
    ext = Path(rel_posix.lower()).suffix
    if ext in _CODE_EXTS:
        return FileCategory.CODE
    if ext in _DOCS_EXTS:
        return FileCategory.DOCS
    if ext in _CONFIG_EXTS:
        return FileCategory.CONFIG
    if ext in _LARGE_DATA_EXTS:
        return FileCategory.DATA
    return FileCategory.OTHER


def _estimate_mcp_server_overhead(
    name: str,
    server_cfg: dict[str, Any],
) -> tuple[int, int]:
    """Estimate tool count and schema token overhead for a single MCP server."""
    explicit_tools = server_cfg.get("tools")
    if isinstance(explicit_tools, list) and explicit_tools:
        count = len(explicit_tools)
        return count, count * _DEFAULT_MCP_TOKENS_PER_TOOL

    searchable = " ".join(
        [
            name.lower(),
            str(server_cfg.get("command", "")).lower(),
            " ".join(str(a).lower() for a in server_cfg.get("args", []) if isinstance(a, str)),
            str(server_cfg.get("url", "")).lower(),
        ]
    )
    for keyword, (tools, tokens) in _KNOWN_MCP_PROFILES.items():
        if keyword in searchable:
            return tools, tokens

    return _DEFAULT_MCP_TOOLS, _DEFAULT_MCP_TOOLS * _DEFAULT_MCP_TOKENS_PER_TOOL


def _parse_mcp_config(rel_posix: str, raw_text: str) -> list[McpServerAudit]:
    """Parse an MCP JSON configuration file with strict secret redaction."""
    try:
        parsed: Any = json.loads(raw_text)
    except json.JSONDecodeError:
        return []

    if not isinstance(parsed, dict):
        return []

    servers_obj = parsed.get("mcpServers")
    if not isinstance(servers_obj, dict):
        servers_obj = parsed.get("servers")
    if not isinstance(servers_obj, dict):
        return []

    audits: list[McpServerAudit] = []
    for server_name, raw_cfg in servers_obj.items():
        if not isinstance(raw_cfg, dict):
            continue
        name = str(server_name)

        command_val = raw_cfg.get("command")
        args_val = raw_cfg.get("args")
        command_str: str | None = None
        if isinstance(command_val, str):
            parts = [command_val]
            if isinstance(args_val, list):
                parts.extend(str(a) for a in args_val)
            command_str = redact_text(" ".join(parts))

        url_val = raw_cfg.get("url") or raw_cfg.get("serverUrl")
        url_str = redact_url(str(url_val)) if isinstance(url_val, str) else None

        transport = "remote" if url_str else "stdio"

        # Record ONLY env key names — NEVER store values!
        env_obj = raw_cfg.get("env")
        env_keys = sorted(str(k) for k in env_obj) if isinstance(env_obj, dict) else []

        est_tools, est_tokens = _estimate_mcp_server_overhead(name, raw_cfg)
        warnings: list[str] = []
        if est_tokens >= 3500:
            warnings.append(
                f"High schema overhead (~{est_tokens:,} tokens across ~{est_tools} tools)."
            )
        if env_keys:
            warnings.append(f"{len(env_keys)} env var(s) configured (values redacted).")

        audits.append(
            McpServerAudit(
                name=name,
                config_path=rel_posix,
                command=command_str,
                url=url_str,
                env_keys=env_keys,
                estimated_tools=est_tools,
                estimated_tokens=est_tokens,
                transport=transport,
                warnings=warnings,
            )
        )

    return audits


def _find_duplicate_rule_lines(
    rule_texts: dict[str, str],
) -> tuple[list[DuplicateRuleLine], dict[str, int]]:
    """Detect normalized instruction lines duplicated across >= 2 rule files."""
    line_to_files: dict[str, set[str]] = defaultdict(set)
    line_display: dict[str, str] = {}

    for rel_path, text in rule_texts.items():
        seen_in_file: set[str] = set()
        for raw_line in text.splitlines():
            stripped = raw_line.strip()
            if len(stripped) < 18:
                continue
            # Skip decorative markdown separators.
            if set(stripped) <= {"-", "=", "*", "_", "#", "`"}:
                continue
            normalized = " ".join(stripped.lower().split())
            if normalized in seen_in_file:
                continue
            seen_in_file.add(normalized)
            line_to_files[normalized].add(rel_path)
            if normalized not in line_display:
                line_display[normalized] = redact_text(stripped)

    duplicates: list[DuplicateRuleLine] = []
    per_file_counts: dict[str, int] = defaultdict(int)

    for normalized, files_set in sorted(line_to_files.items()):
        if len(files_set) >= 2:
            sorted_files = sorted(files_set)
            duplicates.append(DuplicateRuleLine(line=line_display[normalized], files=sorted_files))
            for file_path in sorted_files:
                per_file_counts[file_path] += 1

    return duplicates, dict(per_file_counts)


def _compute_health_score(
    *,
    total_tokens: int,
    waste_pct: float,
    rule_files: list[RuleFileAudit],
    duplicate_lines_count: int,
    mcp_overhead_tokens: int,
) -> tuple[int, str]:
    """Calculate the 0-100 Context Health Score and corresponding letter grade."""
    score = 100
    score -= min(40, round(waste_pct * 0.8))

    bloated_rules = sum(1 for r in rule_files if r.is_bloated)
    score -= min(20, bloated_rules * 8)

    score -= min(10, duplicate_lines_count)

    if mcp_overhead_tokens > 5000:
        score -= min(20, int((mcp_overhead_tokens - 5000) / 1000))

    if total_tokens > 200_000:
        score -= 10
    elif total_tokens > 128_000:
        score -= 5

    score = max(0, min(100, score))

    if score >= 90:
        grade = "A"
    elif score >= 75:
        grade = "B"
    elif score >= 60:
        grade = "C"
    elif score >= 40:
        grade = "D"
    else:
        grade = "F"

    return score, grade


def _compute_budgets(total_tokens: int, config: ProjectConfig) -> list[ContextBudget]:
    """Compute context window utilization across major LLM context sizes."""
    budgets: list[ContextBudget] = []
    windows = {name: size for _, name, size in MODEL_WINDOWS}
    windows.update(config.windows)
    for model_name, window_tokens in windows.items():
        usage_pct = round((total_tokens / window_tokens) * 100.0, 2)
        remaining = max(0, window_tokens - total_tokens)
        overflow = max(0, total_tokens - window_tokens)
        budgets.append(
            ContextBudget(
                model_name=model_name,
                window_tokens=window_tokens,
                used_tokens=total_tokens,
                usage_pct=usage_pct,
                remaining_tokens=remaining,
                overflow_tokens=overflow,
            )
        )
    return budgets


def scan_directory(
    root: Path,
    *,
    include_ignored: bool = False,
    top_n: int = 10,
    use_exact: bool = False,
    config: ProjectConfig | None = None,
) -> ScanReport:
    """Scan a directory and produce a complete ``ScanReport``.

    Args:
        root: Directory path to scan.
        include_ignored: When True, include files matched by ignore files and
            default skip directories (except ``.git``).
        top_n: Number of top token-consuming files to populate in ``top_hogs``.
        use_exact: When True, use ``tiktoken`` if installed.
        config: Project settings, loaded from the scan root when omitted.

    Returns:
        Populated ``ScanReport`` instance.
    """
    resolved_root = root.resolve()
    if not resolved_root.exists() or not resolved_root.is_dir():
        msg = f"Scan target is not a valid directory: {resolved_root}"
        raise FileNotFoundError(msg)

    if config is None:
        config = load_config(resolved_root)
    matcher = (
        _IgnoreMatcher.from_root(resolved_root, config)
        if not include_ignored
        else _IgnoreMatcher([])
    )
    backend = get_tokenizer_backend(prefer_exact=use_exact)

    files: list[FileEntry] = []
    rule_audits: list[RuleFileAudit] = []
    rule_texts: dict[str, str] = {}
    mcp_servers: list[McpServerAudit] = []
    waste_items: list[WasteItem] = []

    skipped_files = 0
    total_bytes = 0

    category_totals: dict[FileCategory, int] = defaultdict(int)

    for dirpath_str, dirnames, filenames in os.walk(resolved_root, topdown=True):
        dirpath = Path(dirpath_str)
        rel_dir = dirpath.relative_to(resolved_root)

        # Prune skipped directories in-place so os.walk never descends into them.
        kept_dirs: list[str] = []
        for dirname in sorted(dirnames):
            if dirname in _ALWAYS_SKIP_DIRS:
                continue
            if not include_ignored and dirname in DEFAULT_SKIP_DIRS:
                continue
            rel_subdir = (rel_dir / dirname).as_posix() if rel_dir != Path(".") else dirname
            if not include_ignored and matcher.is_ignored(rel_subdir, is_dir=True):
                continue
            kept_dirs.append(dirname)
        dirnames[:] = kept_dirs

        for filename in sorted(filenames):
            file_path = dirpath / filename
            if file_path.is_symlink():
                skipped_files += 1
                continue

            rel_posix = (rel_dir / filename).as_posix() if rel_dir != Path(".") else filename

            if not include_ignored and matcher.is_ignored(rel_posix, is_dir=False):
                skipped_files += 1
                continue

            rule_tool = _detect_rule_tool(rel_posix)
            is_mcp = _is_mcp_config(rel_posix)
            need_text = rule_tool is not None or is_mcp

            stats = inspect_file(file_path, use_exact=use_exact, keep_text=need_text)
            if stats.is_binary:
                skipped_files += 1
                continue

            total_bytes += stats.size_bytes

            reason: str | None = None
            if rule_tool is not None:
                category = FileCategory.RULES
                if stats.text_sample is not None:
                    rule_texts[rel_posix] = stats.text_sample
                is_bloated = stats.tokens > _BLOATED_RULE_THRESHOLD
                warnings: list[str] = []
                if is_bloated:
                    warnings.append(
                        f"Bloated rule file ({stats.tokens:,} tokens > "
                        f"{_BLOATED_RULE_THRESHOLD:,} recommended)."
                    )
                rule_audits.append(
                    RuleFileAudit(
                        path=rel_posix,
                        tool=rule_tool,
                        tokens=stats.tokens,
                        lines=stats.lines,
                        is_bloated=is_bloated,
                        warnings=warnings,
                    )
                )
            elif is_mcp:
                category = FileCategory.MCP
                if stats.text_sample is not None:
                    mcp_servers.extend(_parse_mcp_config(rel_posix, stats.text_sample))
            else:
                waste_info = _detect_waste(rel_posix, stats.tokens, stats.size_bytes)
                if waste_info is not None:
                    waste_type, suggested_pattern, waste_reason = waste_info
                    category = FileCategory.WASTE
                    reason = waste_reason
                    waste_items.append(
                        WasteItem(
                            path=rel_posix,
                            tokens=stats.tokens,
                            size_bytes=stats.size_bytes,
                            waste_type=waste_type,
                            suggested_pattern=suggested_pattern,
                            reason=waste_reason,
                        )
                    )
                else:
                    category = _classify_regular_file(rel_posix)

            category_totals[category] += stats.tokens
            files.append(
                FileEntry(
                    path=rel_posix,
                    size_bytes=stats.size_bytes,
                    tokens=stats.tokens,
                    lines=stats.lines,
                    category=category,
                    is_binary=False,
                    truncated=stats.truncated,
                    reason=reason,
                )
            )

    # Cross-file duplicate detection for AI rule files.
    duplicate_rule_lines, dup_counts = _find_duplicate_rule_lines(rule_texts)
    for audit in rule_audits:
        dup_count = dup_counts.get(audit.path, 0)
        audit.duplicate_lines = dup_count
        if dup_count > 0:
            audit.warnings.append(
                f"{dup_count} instruction line(s) duplicated in another rule file."
            )

    files.sort(key=lambda item: item.tokens, reverse=True)
    rule_audits.sort(key=lambda item: item.tokens, reverse=True)
    mcp_servers.sort(key=lambda item: item.estimated_tokens, reverse=True)
    waste_items.sort(key=lambda item: item.tokens, reverse=True)

    mcp_overhead_tokens = sum(server.estimated_tokens for server in mcp_servers)
    file_tokens = sum(entry.tokens for entry in files)
    total_tokens = file_tokens + mcp_overhead_tokens

    code_tokens = category_totals[FileCategory.CODE]
    docs_tokens = category_totals[FileCategory.DOCS]
    config_tokens = category_totals[FileCategory.CONFIG] + category_totals[FileCategory.MCP]
    rules_tokens = category_totals[FileCategory.RULES]
    waste_tokens = category_totals[FileCategory.WASTE]
    other_tokens = category_totals[FileCategory.DATA] + category_totals[FileCategory.OTHER]

    waste_pct = round((waste_tokens / total_tokens) * 100.0, 2) if total_tokens > 0 else 0.0
    health_score, health_grade = _compute_health_score(
        total_tokens=total_tokens,
        waste_pct=waste_pct,
        rule_files=rule_audits,
        duplicate_lines_count=len(duplicate_rule_lines),
        mcp_overhead_tokens=mcp_overhead_tokens,
    )

    budgets = _compute_budgets(total_tokens, config)
    top_hogs = files[: max(0, top_n)]

    return ScanReport(
        root_path=str(resolved_root),
        tokenizer_backend=backend,
        total_files=len(files),
        skipped_files=skipped_files,
        total_bytes=total_bytes,
        total_tokens=total_tokens,
        code_tokens=code_tokens,
        docs_tokens=docs_tokens,
        config_tokens=config_tokens,
        rules_tokens=rules_tokens,
        mcp_overhead_tokens=mcp_overhead_tokens,
        waste_tokens=waste_tokens,
        other_tokens=other_tokens,
        waste_pct=waste_pct,
        health_score=health_score,
        health_grade=health_grade,
        budgets=budgets,
        files=files,
        rule_files=rule_audits,
        duplicate_rule_lines=duplicate_rule_lines,
        mcp_servers=mcp_servers,
        waste_items=waste_items,
        top_hogs=top_hogs,
    )
