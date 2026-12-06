"""Stage 11 schemas: what the renderer produced."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

# ---- Output (handed to other stages) ----


@dataclass
class RenderResult:
    """Paths of everything the renderer produced, plus every layout / fit issue found."""

    pptx_path: Path
    pdf_path: Path | None
    thumb_paths: list[Path] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
