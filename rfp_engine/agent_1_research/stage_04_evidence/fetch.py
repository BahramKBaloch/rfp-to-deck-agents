"""Fetch + snapshot: our own copy of every source, content-addressed and shared across runs.

Layout under EVIDENCE_DIR:
  snapshots/<sha256>.txt   normalised text (sha256 of that text)
  snapshots/<sha256>.json  metadata: url, final_url, title, sitename, published_year, content_type, retrieved_at
  urls/<sha256(url)>.json  URL cache -> snapshot hash (only successful fetches are cached)

HTML goes through trafilatura (tables kept); PDFs through pypdf. Pages that return too little text are treated
as paywalled / JS-only and rejected upstream as 'paywalled_or_unfetchable'.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx
import trafilatura

from rfp_engine.agent_1_research.stage_01_intake.loader import normalise_text, pdf_bytes_to_text
from rfp_engine.core.runstore import EVIDENCE_DIR, now_iso

USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/131.0.0.0 Safari/537.36")
HEADERS = {"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,application/pdf;q=0.9,*/*;q=0.8",
           "Accept-Language": "en-GB,en;q=0.9"}
TIMEOUT_S = 20.0
MAX_BYTES = 20_000_000
MAX_PDF_PAGES = 80
MIN_TEXT_CHARS = 500
_YEAR = re.compile(r"\b(19|20)\d{2}\b")


@dataclass
class Snapshot:
    """Result of fetching one URL. `ok` False means the source could not be used (see `error`)."""

    url: str
    ok: bool
    sha256: str = ""
    final_url: str = ""
    title: str = ""
    sitename: str = ""
    published_year: int | None = None
    content_type: str = ""
    retrieved_at: str = ""
    error: str = ""
    from_cache: bool = False
    text: str = ""

    def meta(self) -> dict:
        """Metadata without the text (what gets written next to the snapshot)."""
        d = asdict(self)
        d.pop("text")
        d.pop("from_cache")
        return d


def _store_dir(sub: str) -> Path:
    p = EVIDENCE_DIR / sub
    p.mkdir(parents=True, exist_ok=True)
    return p


def _url_key(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()


def snapshot_path(sha: str) -> Path:
    """Path of the stored text for a snapshot hash."""
    return _store_dir("snapshots") / f"{sha}.txt"


def load_snapshot(sha: str) -> Snapshot | None:
    """Load a stored snapshot (text + metadata) by hash; None if it is not in the store."""
    txt, meta = snapshot_path(sha), _store_dir("snapshots") / f"{sha}.json"
    if not (txt.exists() and meta.exists()):
        return None
    data = json.loads(meta.read_text())
    return Snapshot(**data, text=txt.read_text(), from_cache=True)


def _year_from_date(date: str | None) -> int | None:
    m = _YEAR.search(date or "")
    return int(m.group(0)) if m else None


def html_to_text(html: str, url: str) -> tuple[str, str, str, int | None]:
    """(text, title, sitename, published_year) from an HTML page via trafilatura."""
    text = trafilatura.extract(html, url=url, include_tables=True, include_comments=False, favor_recall=True) or ""
    meta = trafilatura.extract_metadata(html, default_url=url)
    title = (meta.title or "") if meta else ""
    sitename = (meta.sitename or "") if meta else ""
    year = _year_from_date(meta.date) if meta else None
    return text, title, sitename, year


def _is_pdf(resp: httpx.Response, url: str) -> bool:
    ctype = resp.headers.get("content-type", "").lower()
    return "application/pdf" in ctype or resp.content[:5] == b"%PDF-" or url.lower().split("?")[0].endswith(".pdf")


def _extract(resp: httpx.Response, url: str) -> tuple[str, str, str, int | None]:
    if _is_pdf(resp, url):
        return pdf_bytes_to_text(resp.content, max_pages=MAX_PDF_PAGES), "", "", None
    return html_to_text(resp.text, url)


def _save(snap: Snapshot) -> None:
    snapshot_path(snap.sha256).write_text(snap.text)
    (_store_dir("snapshots") / f"{snap.sha256}.json").write_text(json.dumps(snap.meta(), indent=1))
    (_store_dir("urls") / f"{_url_key(snap.url)}.json").write_text(json.dumps({"url": snap.url, "sha256": snap.sha256}))


def _cached(url: str) -> Snapshot | None:
    p = _store_dir("urls") / f"{_url_key(url)}.json"
    if not p.exists():
        return None
    return load_snapshot(json.loads(p.read_text())["sha256"])


def _download(url: str, client: httpx.Client) -> Snapshot:
    resp = client.get(url)
    if resp.status_code >= 400:
        return Snapshot(url=url, ok=False, error=f"HTTP {resp.status_code}", retrieved_at=now_iso())
    if len(resp.content) > MAX_BYTES:
        return Snapshot(url=url, ok=False, error=f"response too large ({len(resp.content):,} bytes)", retrieved_at=now_iso())
    raw, title, sitename, year = _extract(resp, url)
    text = normalise_text(raw) if raw.strip() else ""
    if len(text) < MIN_TEXT_CHARS:
        return Snapshot(url=url, ok=False, error=f"only {len(text)} chars of text (paywall, login or JS-only page)",
                        retrieved_at=now_iso())
    sha = hashlib.sha256(text.encode()).hexdigest()
    return Snapshot(url=url, ok=True, sha256=sha, final_url=str(resp.url), title=title, sitename=sitename,
                    published_year=year, content_type=resp.headers.get("content-type", ""), retrieved_at=now_iso(), text=text)


def fetch_snapshot(url: str, client: httpx.Client | None = None, use_cache: bool = True) -> Snapshot:
    """Fetch a URL, extract text and store a content-addressed snapshot. Never raises for network/HTTP errors:
    failures come back as Snapshot(ok=False, error=...). Successful fetches are cached by URL."""
    if use_cache and (hit := _cached(url)) is not None:
        return hit
    own = client is None
    client = client or httpx.Client(headers=HEADERS, timeout=TIMEOUT_S, follow_redirects=True)
    try:
        snap = _download(url, client)
    except Exception as e:  # noqa: BLE001 - network, bad URL, unknown charset, malformed PDF/HTML (pypdf and
        # trafilatura raise many types): recorded on the snapshot and in the register, never swallowed silently
        snap = Snapshot(url=url, ok=False, error=f"{type(e).__name__}: {str(e)[:200]}", retrieved_at=now_iso())
    finally:
        if own:
            client.close()
    if snap.ok:
        _save(snap)
    return snap
