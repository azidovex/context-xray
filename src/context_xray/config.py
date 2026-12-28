"""Project settings read from the scanned directory."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, ValidationError, field_validator

from context_xray.security import redact_text

MODEL_WINDOWS: tuple[tuple[str, str, int], ...] = (
    ("200k", "Claude (200k)", 200_000),
    ("128k", "GPT (128k)", 128_000),
    ("1m", "Gemini (1M)", 1_000_000),
)
WINDOW_NAMES = {key: name for key, name, _ in MODEL_WINDOWS}


class ConfigError(ValueError):
    """Raised when project settings cannot be read or validated."""


class ProjectConfig(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    max_tokens: PositiveInt | None = None
    max_rules_tokens: PositiveInt | None = None
    max_waste_pct: float | None = Field(default=None, ge=0, le=100)
    ignore: list[str] = Field(default_factory=list)
    windows: dict[str, PositiveInt] = Field(default_factory=dict)

    @field_validator("windows")
    @classmethod
    def validate_window_names(cls, windows: dict[str, int]) -> dict[str, int]:
        """Window names appear directly in terminal and Markdown reports."""
        for name in windows:
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", name) or redact_text(name) != name:
                raise ValueError("invalid window name")
            if name in WINDOW_NAMES:
                raise ValueError("window name already in use")
        return windows


def load_config(root: Path) -> ProjectConfig:
    """Prefer the dedicated file over [tool.context_xray] in pyproject.toml."""
    for filename in (".context-xray.toml", "pyproject.toml"):
        path = root / filename
        if path.is_symlink() or not path.is_file():
            continue
        try:
            with path.open("rb") as stream:
                data = tomllib.load(stream)
        except (OSError, UnicodeError, tomllib.TOMLDecodeError):
            raise ConfigError(f"Cannot read valid TOML from {filename}") from None
        if filename == "pyproject.toml":
            tools = data.get("tool", {})
            data = tools.get("context_xray", {}) if isinstance(tools, dict) else {}
        try:
            return ProjectConfig.model_validate(data)
        except ValidationError as exc:
            # Do not expose configuration values or arbitrary keys in CLI errors.
            location = exc.errors()[0]["loc"]
            field = (
                location[0]
                if location and location[0] in ProjectConfig.model_fields
                else "settings"
            )
            raise ConfigError(f"Invalid {field} in {filename}") from None
    return ProjectConfig()
