"""Shared types for program archive importers."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Detection:
    vendor: str
    format: str
    label: str
    project_file: str | None = None
    supported: bool = False
    message: str = ""


@dataclass
class ImportResult:
    ok: bool
    detection: Detection
    files: dict[str, dict[str, bytes]] = field(default_factory=lambda: {"xml": {}, "pack": {}})
    ir: dict[str, Any] | None = None
    skipped: list[str] = field(default_factory=list)
    message: str = ""
    convert_log: str = ""
