"""PPTX -> PDF (LibreOffice headless) -> PNG thumbnails (poppler ``pdftoppm``)."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

_SOFFICE_CANDIDATES = (
    "soffice",
    "libreoffice",
    "/opt/homebrew/bin/soffice",
    "/Applications/LibreOffice.app/Contents/MacOS/soffice",
)
CONVERT_TIMEOUT_S = 240


class ConversionError(RuntimeError):
    """LibreOffice or pdftoppm is installed but failed to convert the deck."""


def find_soffice() -> str | None:
    """Path to a LibreOffice binary, or None if not installed."""
    for cand in _SOFFICE_CANDIDATES:
        found = shutil.which(cand) or (cand if os.path.isabs(cand) and os.access(cand, os.X_OK) else None)
        if found:
            return found
    return None


def to_pdf(pptx_path: Path, out_dir: Path) -> Path | None:
    """Convert a deck to ``out_dir/<stem>.pdf``. Returns None if LibreOffice is not installed.

    Uses a throw-away LibreOffice user profile so parallel conversions never share (and lock) a profile.
    Raises :class:`ConversionError` if LibreOffice runs but produces no PDF.
    """
    soffice = find_soffice()
    if soffice is None:
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    pdf = out_dir / f"{pptx_path.stem}.pdf"
    pdf.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(prefix="lo_profile_") as profile:
        cmd = [
            soffice,
            f"-env:UserInstallation={Path(profile).as_uri()}",
            "--headless",
            "--norestore",
            "--convert-to",
            "pdf",
            "--outdir",
            str(out_dir),
            str(pptx_path),
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=CONVERT_TIMEOUT_S, check=False)
        except subprocess.TimeoutExpired as exc:
            raise ConversionError(f"LibreOffice timed out after {CONVERT_TIMEOUT_S}s converting {pptx_path.name}") from exc
    if not pdf.exists():
        raise ConversionError(f"LibreOffice produced no PDF for {pptx_path.name}: {(proc.stderr or proc.stdout).strip()[:500]}")
    return pdf


def to_pngs(pdf_path: Path, out_dir: Path, dpi: int = 80) -> list[Path]:
    """Rasterise every PDF page to ``out_dir/<stem>-NN.png``. Returns [] if pdftoppm is not installed."""
    pdftoppm = shutil.which("pdftoppm") or ("/opt/homebrew/bin/pdftoppm" if os.access("/opt/homebrew/bin/pdftoppm", os.X_OK) else None)
    if pdftoppm is None:
        return []
    out_dir.mkdir(parents=True, exist_ok=True)
    prefix = out_dir / pdf_path.stem
    for stale in out_dir.glob(f"{pdf_path.stem}-*.png"):
        stale.unlink()
    proc = subprocess.run(
        [pdftoppm, "-png", "-r", str(dpi), str(pdf_path), str(prefix)],
        capture_output=True,
        text=True,
        timeout=CONVERT_TIMEOUT_S,
        check=False,
    )
    if proc.returncode != 0:
        raise ConversionError(f"pdftoppm failed on {pdf_path.name}: {proc.stderr.strip()[:500]}")
    return sorted(out_dir.glob(f"{pdf_path.stem}-*.png"))


def to_pdf_and_thumbs(pptx_path: Path, out_dir: Path, dpi: int = 80) -> tuple[Path | None, list[Path]]:
    """Convert a deck to ``out_dir/<stem>.pdf`` and ``out_dir/thumbs/<stem>-NN.png``.

    Returns ``(None, [])`` when LibreOffice is not installed and ``(pdf, [])`` when poppler is missing.
    Raises :class:`ConversionError` when an installed tool fails.
    """
    pdf = to_pdf(pptx_path, out_dir)
    if pdf is None:
        return None, []
    return pdf, to_pngs(pdf, out_dir / "thumbs", dpi=dpi)
