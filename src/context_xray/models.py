"""Pydantic v2 data models for context-xray reports and audits."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field


class FileCategory(StrEnum):
    """High-level category for a scanned file in the context window."""

    CODE = "code"
    DOCS = "docs"
    CONFIG = "config"
    RULES = "rules"
    MCP = "mcp"
    WASTE = "waste"
    DATA = "data"
    OTHER = "other"


class FileEntry(BaseModel):
    """Token and size accounting for a single scanned file."""

    path: str = Field(description="Relative POSIX path from the scan root.")
    size_bytes: int = Field(ge=0, description="File size in bytes.")
    tokens: int = Field(ge=0, description="Estimated or exact token count.")
    lines: int = Field(ge=0, description="Number of lines in the file.")
    category: FileCategory = Field(description="Assigned context category.")
    is_binary: bool = Field(default=False, description="Whether the file is binary.")
    truncated: bool = Field(
        default=False,
        description="Whether tokens were extrapolated from a capped prefix read.",
    )
    reason: str | None = Field(
        default=None,
        description="Optional explanation for waste or special classification.",
    )


class DuplicateRuleLine(BaseModel):
    """A normalized instruction line duplicated across multiple AI rule files."""

    line: str = Field(description="Redacted instruction line text.")
    files: list[str] = Field(description="Rule files containing this instruction.")


class RuleFileAudit(BaseModel):
    """Audit details for a single AI coding agent rule file."""

    path: str = Field(description="Relative POSIX path to the rule file.")
    tool: str = Field(description="AI tool associated with this rule file.")
    tokens: int = Field(ge=0, description="Token count of the rule file.")
    lines: int = Field(ge=0, description="Line count of the rule file.")
    is_bloated: bool = Field(
        default=False,
        description="True when the rule file exceeds 2,000 tokens.",
    )
    duplicate_lines: int = Field(
        default=0,
        ge=0,
        description="Count of lines duplicated in other rule files.",
    )
    warnings: list[str] = Field(
        default_factory=list,
        description="Actionable warnings for this rule file.",
    )


class McpServerAudit(BaseModel):
    """Audit details for a configured MCP server (with secrets strictly redacted)."""

    name: str = Field(description="Server identifier from the MCP configuration.")
    config_path: str = Field(description="Relative POSIX path to the MCP config file.")
    command: str | None = Field(
        default=None,
        description="Redacted command used to launch the server, if stdio.",
    )
    url: str | None = Field(
        default=None,
        description="Redacted endpoint URL, if remote/SSE/HTTP.",
    )
    env_keys: list[str] = Field(
        default_factory=list,
        description="Environment variable names configured (values are never stored).",
    )
    estimated_tools: int = Field(
        ge=0,
        description="Estimated number of tool definitions exposed by this server.",
    )
    estimated_tokens: int = Field(
        ge=0,
        description="Estimated tool-schema token overhead injected into context.",
    )
    transport: str = Field(
        default="stdio",
        description="Transport mechanism (stdio or remote).",
    )
    warnings: list[str] = Field(
        default_factory=list,
        description="Warnings about overhead or configuration.",
    )


class WasteItem(BaseModel):
    """A detected context hog or waste file that inflates token consumption."""

    path: str = Field(description="Relative POSIX path to the waste file.")
    tokens: int = Field(ge=0, description="Tokens consumed by this file.")
    size_bytes: int = Field(ge=0, description="Size in bytes.")
    waste_type: str = Field(description="Category of waste (e.g. lockfile, minified, large-data).")
    suggested_pattern: str = Field(description="Recommended ignore pattern.")
    reason: str = Field(description="Human-readable explanation of why this is waste.")


class ContextBudget(BaseModel):
    """Context window utilization for a specific frontier LLM."""

    model_name: str = Field(description="Display name of the model context window.")
    window_tokens: int = Field(gt=0, description="Maximum context window size in tokens.")
    used_tokens: int = Field(ge=0, description="Total tokens consumed by the project.")
    usage_pct: float = Field(ge=0.0, description="Percentage of the window consumed.")
    remaining_tokens: int = Field(ge=0, description="Remaining tokens before overflow.")
    overflow_tokens: int = Field(ge=0, description="Tokens exceeding the context window.")


class ScanReport(BaseModel):
    """Complete context-xray scan report for a directory."""

    root_path: str = Field(description="Absolute path of the scanned directory.")
    tokenizer_backend: str = Field(description="Tokenizer backend used (heuristic or tiktoken).")
    total_files: int = Field(ge=0, description="Total scanned files.")
    skipped_files: int = Field(ge=0, description="Files skipped via ignore rules or binaries.")
    total_bytes: int = Field(ge=0, description="Total bytes across scanned files.")
    total_tokens: int = Field(ge=0, description="Total tokens including MCP schema overhead.")
    code_tokens: int = Field(ge=0, description="Tokens in source code files.")
    docs_tokens: int = Field(ge=0, description="Tokens in documentation files.")
    config_tokens: int = Field(ge=0, description="Tokens in configuration files.")
    rules_tokens: int = Field(ge=0, description="Tokens in AI rule files.")
    mcp_overhead_tokens: int = Field(ge=0, description="Estimated MCP tool-schema token overhead.")
    waste_tokens: int = Field(ge=0, description="Tokens in lockfiles, minified, or bloat files.")
    other_tokens: int = Field(ge=0, description="Tokens in other/data files.")
    waste_pct: float = Field(ge=0.0, description="Percentage of total tokens classified as waste.")
    health_score: int = Field(ge=0, le=100, description="Context Health Score from 0 to 100.")
    health_grade: str = Field(description="Letter grade derived from health_score (A-F).")
    budgets: list[ContextBudget] = Field(description="Utilization against major LLM windows.")
    files: list[FileEntry] = Field(
        description="All scanned files sorted by token count descending."
    )
    rule_files: list[RuleFileAudit] = Field(description="Audited AI rule files.")
    duplicate_rule_lines: list[DuplicateRuleLine] = Field(
        default_factory=list,
        description="Instruction lines duplicated across multiple rule files.",
    )
    mcp_servers: list[McpServerAudit] = Field(description="Audited MCP servers.")
    waste_items: list[WasteItem] = Field(description="Detected context hogs / waste files.")
    top_hogs: list[FileEntry] = Field(description="Top token-consuming files.")


class IgnoreRecommendation(BaseModel):
    """Recommended ignore-file update with projected token savings."""

    target_file: str = Field(description="Target tool's ignore filename.")
    patterns_to_add: list[str] = Field(description="New ignore patterns to append.")
    existing_patterns: list[str] = Field(description="Patterns already present in target_file.")
    tokens_before: int = Field(ge=0, description="Total tokens before applying recommendations.")
    tokens_after: int = Field(ge=0, description="Projected total tokens after applying.")
    tokens_saved: int = Field(ge=0, description="Projected tokens reclaimed.")
    savings_pct: float = Field(ge=0.0, description="Percentage of total tokens reclaimed.")
    affected_files: list[str] = Field(description="Files excluded by the recommended patterns.")
    applied: bool = Field(default=False, description="Whether changes were written to disk.")


class FileTokenDelta(BaseModel):
    """Per-file token change between a base git ref and the current workspace."""

    path: str = Field(description="Relative POSIX path.")
    tokens_before: int = Field(ge=0, description="Token count at base_ref.")
    tokens_after: int = Field(ge=0, description="Token count in current working tree.")
    delta_tokens: int = Field(description="Token difference (after - before).")
    status: str = Field(description="Change status: added, modified, or removed.")


class DiffReport(BaseModel):
    """Context-window diff between a git ref and the current working directory."""

    base_ref: str = Field(description="Git ref compared against.")
    root_path: str = Field(description="Absolute path of the repository.")
    total_tokens_before: int = Field(ge=0)
    total_tokens_after: int = Field(ge=0)
    total_tokens_delta: int
    total_tokens_delta_pct: float
    rules_tokens_before: int = Field(ge=0)
    rules_tokens_after: int = Field(ge=0)
    rules_tokens_delta: int
    mcp_tokens_before: int = Field(ge=0)
    mcp_tokens_after: int = Field(ge=0)
    mcp_tokens_delta: int
    waste_tokens_before: int = Field(ge=0)
    waste_tokens_after: int = Field(ge=0)
    waste_tokens_delta: int
    health_score_before: int = Field(ge=0, le=100)
    health_score_after: int = Field(ge=0, le=100)
    top_growing_files: list[FileTokenDelta] = Field(default_factory=list)
    top_shrinking_files: list[FileTokenDelta] = Field(default_factory=list)
