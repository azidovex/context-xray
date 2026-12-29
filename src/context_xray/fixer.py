"""Safe ignore-file optimizer for AI coding tools."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from context_xray.models import IgnoreRecommendation, ScanReport

FixTarget = Literal["claude", "cursor", "aider", "windsurf", "both", "all"]

_TARGET_FILES: dict[str, tuple[str, ...]] = {
    "claude": (".claudeignore",),
    "cursor": (".cursorignore",),
    "aider": (".aiderignore",),
    "windsurf": (".windsurfignore",),
    "both": (".claudeignore", ".cursorignore"),
    "all": (".claudeignore", ".cursorignore", ".aiderignore", ".windsurfignore"),
}

_HEADER_MARKER = "# Added by context-xray"


def _read_existing_patterns(ignore_path: Path) -> list[str]:
    """Read non-empty, non-comment lines from an existing ignore file."""
    if not ignore_path.is_file():
        return []
    try:
        content = ignore_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return [
        line.strip()
        for line in content.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def _append_patterns_safely(ignore_path: Path, patterns_to_add: list[str]) -> None:
    """Append new ignore patterns without clobbering existing user entries."""
    if not patterns_to_add:
        return

    existing_text = ""
    if ignore_path.is_file():
        existing_text = ignore_path.read_text(encoding="utf-8", errors="replace")

    lines_to_write: list[str] = []
    if existing_text and not existing_text.endswith("\n"):
        lines_to_write.append("")
    if existing_text:
        lines_to_write.append("")
    lines_to_write.append(_HEADER_MARKER)
    lines_to_write.extend(patterns_to_add)

    addition = "\n".join(lines_to_write) + "\n"
    with ignore_path.open("a", encoding="utf-8") as fh:
        fh.write(addition)


def build_ignore_recommendations(
    report: ScanReport,
    *,
    target: FixTarget = "both",
    apply: bool = False,
) -> list[IgnoreRecommendation]:
    """Generate (and optionally apply) ignore-file recommendations from a ScanReport.

    Args:
        report: Completed ``ScanReport`` for the repository.
        target: A single tool, ``both`` (Claude and Cursor), or ``all`` supported tools.
        apply: When True, safely append new patterns to disk without clobbering
            existing user entries. Defaults to False (dry-run).

    Returns:
        List of ``IgnoreRecommendation`` objects, one per target ignore file.
    """
    root = Path(report.root_path)
    target_filenames = _TARGET_FILES[target]
    recommendations: list[IgnoreRecommendation] = []

    # Collect unique suggested patterns in deterministic order, tracking savings.
    pattern_to_items: dict[str, list[tuple[str, int]]] = {}
    for item in report.waste_items:
        pattern_to_items.setdefault(item.suggested_pattern, []).append((item.path, item.tokens))

    for filename in target_filenames:
        ignore_path = root / filename
        existing = _read_existing_patterns(ignore_path)
        existing_set = set(existing)

        patterns_to_add: list[str] = []
        affected_files: list[str] = []
        tokens_saved = 0

        for pattern, entries in pattern_to_items.items():
            if pattern in existing_set:
                continue
            patterns_to_add.append(pattern)
            for rel_path, tok in entries:
                affected_files.append(rel_path)
                tokens_saved += tok

        tokens_before = report.total_tokens
        tokens_after = max(0, tokens_before - tokens_saved)
        savings_pct = round((tokens_saved / tokens_before) * 100.0, 2) if tokens_before > 0 else 0.0

        was_applied = False
        if apply and patterns_to_add:
            _append_patterns_safely(ignore_path, patterns_to_add)
            was_applied = True

        recommendations.append(
            IgnoreRecommendation(
                target_file=filename,
                patterns_to_add=patterns_to_add,
                existing_patterns=existing,
                tokens_before=tokens_before,
                tokens_after=tokens_after,
                tokens_saved=tokens_saved,
                savings_pct=savings_pct,
                affected_files=affected_files,
                applied=was_applied,
            )
        )

    return recommendations
