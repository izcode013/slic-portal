"""SLIC Portal knowledge base: manuals and other PDF files for technicians."""
from __future__ import annotations

import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import fleet

PATH = fleet.BASE_DIR / "slic_portal_knowledge.sqlite"
FILES_DIR = fleet.BASE_DIR / "knowledge_base"
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._\- ]+")

SCHEMA = """
CREATE TABLE IF NOT EXISTS kb_docs (
  id           TEXT PRIMARY KEY,
  title        TEXT NOT NULL,
  file_name    TEXT NOT NULL,
  stored_name  TEXT NOT NULL,
  mime         TEXT NOT NULL DEFAULT 'application/pdf',
  size_bytes   INTEGER NOT NULL DEFAULT 0,
  rig_id       TEXT NOT NULL DEFAULT '',
  notes        TEXT NOT NULL DEFAULT '',
  uploaded_by  TEXT NOT NULL DEFAULT '',
  uploaded_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_kb_docs_uploaded ON kb_docs(uploaded_at DESC);
CREATE INDEX IF NOT EXISTS idx_kb_docs_rig ON kb_docs(rig_id, uploaded_at DESC);
"""


def _conn() -> sqlite3.Connection:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    FILES_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(PATH, timeout=10)
    c.executescript(SCHEMA)
    return c


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clean_title(name: str) -> str:
    text = " ".join((name or "").replace("\\", "/").split("/")[-1].split())
    text = _SAFE_NAME.sub("", text).strip(" ._")
    return text[:120] or "document"


def list_docs(rig_id: str | None = None, limit: int = 100) -> list[dict]:
    """Newest uploads first. Optional filter by fleet rig_id label (e.g. BENCH)."""
    rid = (rig_id or "").strip()
    with _conn() as c:
        c.row_factory = sqlite3.Row
        if rid:
            rows = c.execute(
                "SELECT id, title, file_name, stored_name, mime, size_bytes, rig_id, "
                "notes, uploaded_by, uploaded_at FROM kb_docs "
                "WHERE rig_id = '' OR rig_id = ? "
                "ORDER BY uploaded_at DESC, rowid DESC LIMIT ?",
                (rid, max(1, int(limit))),
            ).fetchall()
        else:
            rows = c.execute(
                "SELECT id, title, file_name, stored_name, mime, size_bytes, rig_id, "
                "notes, uploaded_by, uploaded_at FROM kb_docs "
                "ORDER BY uploaded_at DESC, rowid DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
    return [dict(r) for r in rows]


def get_doc(doc_id: str) -> dict | None:
    did = (doc_id or "").strip()
    if not did:
        return None
    with _conn() as c:
        c.row_factory = sqlite3.Row
        row = c.execute(
            "SELECT id, title, file_name, stored_name, mime, size_bytes, rig_id, "
            "notes, uploaded_by, uploaded_at FROM kb_docs WHERE id = ?",
            (did,),
        ).fetchone()
    return dict(row) if row else None


def file_path(doc: dict) -> Path:
    return FILES_DIR / (doc.get("stored_name") or "")


def add_pdf(
    *,
    data: bytes,
    file_name: str,
    title: str = "",
    rig_id: str = "",
    notes: str = "",
    uploaded_by: str = "",
) -> tuple[dict | None, str | None]:
    """Save a PDF into the knowledge base. Returns (row, error)."""
    raw = data or b""
    if not raw:
        return None, "File is empty."
    if len(raw) > 40 * 1024 * 1024:
        return None, "File is too large (40 MB max)."
    name = _clean_title(file_name)
    lower = name.lower()
    if not lower.endswith(".pdf"):
        return None, "Only PDF files are supported right now."
    # Light sniff: PDF magic
    if not raw[:5].startswith(b"%PDF"):
        return None, "That file does not look like a PDF."
    doc_id = str(uuid.uuid4())
    stored = f"{doc_id}.pdf"
    title_text = (title or "").strip() or Path(name).stem or "Manual"
    path = FILES_DIR / stored
    FILES_DIR.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    when = _now()
    row = {
        "id": doc_id,
        "title": title_text[:200],
        "file_name": name[:200],
        "stored_name": stored,
        "mime": "application/pdf",
        "size_bytes": len(raw),
        "rig_id": (rig_id or "").strip()[:64],
        "notes": (notes or "").strip()[:2000],
        "uploaded_by": (uploaded_by or "").strip()[:64],
        "uploaded_at": when,
    }
    with _conn() as c:
        c.execute(
            "INSERT INTO kb_docs ("
            "id, title, file_name, stored_name, mime, size_bytes, rig_id, notes, "
            "uploaded_by, uploaded_at"
            ") VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                row["id"], row["title"], row["file_name"], row["stored_name"],
                row["mime"], row["size_bytes"], row["rig_id"], row["notes"],
                row["uploaded_by"], row["uploaded_at"],
            ),
        )
    return row, None


def delete_doc(doc_id: str) -> str | None:
    doc = get_doc(doc_id)
    if not doc:
        return "Document not found."
    path = file_path(doc)
    with _conn() as c:
        c.execute("DELETE FROM kb_docs WHERE id = ?", (doc["id"],))
    try:
        if path.is_file():
            path.unlink()
    except OSError:
        pass
    return None


def format_size(n: int | None) -> str:
    try:
        size = int(n or 0)
    except (TypeError, ValueError):
        size = 0
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def export_copy(doc_id: str, dest_dir: str) -> tuple[Path | None, str | None]:
    """Copy a stored PDF to a folder on this server (Portal host). Returns (path, error)."""
    doc = get_doc(doc_id)
    if not doc:
        return None, "Document not found."
    src = file_path(doc)
    if not src.is_file():
        return None, "Stored file is missing on disk."
    folder = Path((dest_dir or "").strip().strip('"'))
    if not folder.is_absolute():
        return None, "Use a full folder path (for example C:\\Users\\…\\Documents\\Manuals)."
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return None, f"Could not create folder: {exc}"
    name = _clean_title(doc.get("file_name") or doc.get("title") or "manual.pdf")
    if not name.lower().endswith(".pdf"):
        name = f"{name}.pdf"
    dest = folder / name
    # Avoid clobbering: title (2).pdf …
    if dest.exists():
        stem = dest.stem
        for n in range(2, 100):
            candidate = folder / f"{stem} ({n}).pdf"
            if not candidate.exists():
                dest = candidate
                break
    try:
        dest.write_bytes(src.read_bytes())
    except OSError as exc:
        return None, f"Could not write file: {exc}"
    return dest, None
