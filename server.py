#!/usr/bin/env python3
"""bnleez Press™ local server (127.0.0.1:47821).

Complete Idea -> Outline -> Drafting -> Ready -> Scheduled -> Published
local-first publication manager for Substack backed by a Markdown knowledge vault.
"""

from __future__ import annotations

import datetime
from difflib import SequenceMatcher
import hashlib
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from brain_scanner import (
    DEFAULT_TOPICS,
    DEFAULT_VAULT,
    clean_filename_title,
    extract_excerpt,
    infer_format,
    infer_ndaa,
    infer_pillar,
    infer_section,
    is_sensitive_rel_path,
    normalize_title,
    parse_frontmatter,
    resolve_drive_root,
    scan_open_brain,
)
from substack_sync import fetch_substack
from gemini_filter import (
    DEFAULT_MODEL as GEMINI_DEFAULT_MODEL,
    clear_api_key as clear_gemini_api_key,
    get_gemini_status,
    save_api_key as save_gemini_api_key,
    tailor_filters as gemini_tailor_filters,
    test_gemini_connection,
)

PORT = int(os.environ.get("BNLEEZ_PRESS_PORT") or os.environ.get("SUBSTACK_STUDIO_PORT") or "47821")
HOST = "127.0.0.1"
VAULT = os.path.realpath(os.environ.get("BNLEEZ_PRESS_VAULT") or os.environ.get("SUBSTACK_STUDIO_VAULT") or DEFAULT_VAULT)
DRIVE_ROOT = resolve_drive_root(VAULT)
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
PUB_DIR = os.path.join(VAULT, "99_System", "Publishing")
MANAGER_FILE = os.path.join(PUB_DIR, "publication-manager.json")
SYNDICATION_FILE = os.path.join(PUB_DIR, "syndication.json")
SUBSTACK_DRAFTS_DIR = os.path.join(VAULT, "03_Outputs", "Substack")
SUBSTACK_QUEUE_DIR = os.path.join(SUBSTACK_DRAFTS_DIR, "Queue")
SUBSTACK_PUBLISHED_DIR = os.path.join(SUBSTACK_DRAFTS_DIR, "Published")
SUBSTACK_RETIRED_DIR = os.path.join(VAULT, "04_Archive", "Retired_Substack_Drafts")
CHANGE_LOG_FILE = os.path.join(VAULT, "00_Context", "change-log.md")
PAGES_DIR = os.path.join(VAULT, "02_Creation", "Concepts_&_Themes", "Pages")

SKIP_SUBSTACK_DIRS = {"Published", "About", "Archive", ".git", ".obsidian", ".trash", ".stversions", ".stfolder"}
ALLOWED_OPEN_EXTS = {".md", ".markdown", ".txt"}
CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "object-src 'none'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'"
)

STAGES = ["idea", "outline", "drafting", "ready", "scheduled", "published", "completed"]
TERMINAL_STAGES = {"published", "completed"}
FORMATS = ["article", "note", "podcast", "video", "live"]
NDAA_STAGES = ["Notice", "Decide", "Assess", "Adapt"]
COMPLETED_DESTINATIONS = [
    "Shared Directly",
    "Classroom",
    "Website",
    "Internal Reference",
    "Book / Manuscript",
    "Private Archive",
]

DEFAULT_CONFIG: dict[str, Any] = {
    "version": 1,
    "publicationUrl": (
        os.environ.get("BNLEEZ_PRESS_PUBLICATION_URL")
        or os.environ.get("SUBSTACK_STUDIO_PUBLICATION_URL")
        or "https://example.substack.com"
    ).strip().rstrip("/"),
    "pillars": [
        {
            "id": "core-essays",
            "name": "Core Essays",
            "color": "#89b4fa",
            "description": "Flagship arguments, frameworks, and deep-dive essays.",
            "weeklyTarget": 1,
        },
        {
            "id": "guides-craft",
            "name": "Guides & Craft",
            "color": "#a6e3a1",
            "description": "Practical workflows, tutorials, and reader-facing playbooks.",
            "weeklyTarget": 1,
        },
        {
            "id": "field-notes",
            "name": "Field Notes",
            "color": "#f9e2af",
            "description": "Behind-the-scenes experiments, tools, and live dispatches.",
            "weeklyTarget": 1,
        },
    ],
    "sections": [
        {
            "id": "main",
            "name": "Main",
            "substackSectionId": None,
            "color": "#89b4fa",
            "description": "Flagship essays & podcast episodes.",
        },
        {
            "id": "field-notes",
            "name": "Field Notes",
            "substackSectionId": None,
            "color": "#f9e2af",
            "description": "Workflows, tools, and builder dispatches.",
        },
        {
            "id": "notes",
            "name": "Notes",
            "substackSectionId": None,
            "color": "#cba6f7",
            "description": "Short-form Substack Notes, observations, quotes, and weekly threads.",
        },
        {
            "id": "general",
            "name": "General",
            "substackSectionId": None,
            "color": "#94e2d5",
            "description": "Main publication announcements and cross-pillar posts.",
        },
    ],
    "items": [],
    "publishedMeta": {},
    "dismissedSuggestions": [],
    "extraScanDirs": [],
    "seriesRoutes": {},
    "lensLabel": "Editorial Lens",
    "lenses": list(NDAA_STAGES),
    "geminiSettings": {
        "mode": "auto",
        "model": GEMINI_DEFAULT_MODEL,
    },
    "filterPresets": [
        {
            "id": "preset_unscheduled_drafts",
            "name": "Unscheduled Drafts",
            "scope": "pipeline",
            "query": "Unpublished articles in the pipeline without a target date",
            "summary": "Unpublished drafts waiting for a target date",
            "filters": {
                "search": "",
                "pillar": "",
                "section": "",
                "format": "article",
                "ndaa": "",
                "stage": "",
                "source": "",
                "queueGroup": "",
                "minWords": None,
                "maxWords": None,
                "scheduled": "unscheduled",
                "published": "unpublished",
                "unsharedOn": "",
                "hasVaultDraft": True,
            },
        },
        {
            "id": "preset_unshared_linkedin",
            "name": "Needs LinkedIn Share",
            "scope": "published",
            "query": "Published articles not yet shared on LinkedIn",
            "summary": "Published articles missing a LinkedIn share",
            "filters": {
                "search": "",
                "pillar": "",
                "section": "",
                "format": "article",
                "ndaa": "",
                "stage": "",
                "source": "",
                "queueGroup": "",
                "minWords": None,
                "maxWords": None,
                "scheduled": "",
                "published": "",
                "unsharedOn": "linkedin",
                "hasVaultDraft": None,
            },
        },
        {
            "id": "preset_rich_ideas",
            "name": "Rich Ideas (500+ words)",
            "scope": "brain",
            "query": "Substantial vault notes with 500 or more words ready to adapt",
            "summary": "Vault seeds with at least 500 words",
            "filters": {
                "search": "",
                "pillar": "",
                "section": "",
                "format": "",
                "ndaa": "",
                "stage": "",
                "source": "",
                "queueGroup": "",
                "minWords": 500,
                "maxWords": None,
                "scheduled": "",
                "published": "",
                "unsharedOn": "",
                "hasVaultDraft": None,
            },
        },
    ],
}

_STATE_LOCK = threading.Lock()
_BRAIN_CACHE: dict[str, Any] = {"t": 0.0, "data": None}
_PUB_ARCHIVE_CACHE: dict[str, Any] = {"t": 0.0, "data": []}

_MATCH_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "your", "how", "why",
    "what", "when", "into", "about", "are", "not", "you", "can", "will", "using",
    "more", "than", "have", "has", "was", "were", "their", "our", "out", "all",
    "one", "two", "guide", "english", "language", "writing",
}


def _canon_url(url: str) -> str:
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        sp = urllib.parse.urlsplit(raw)
        host = (sp.hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        path = (sp.path or "").rstrip("/").lower()
        return f"{host}{path}" if host else ""
    except ValueError:
        return ""


def _url_slug_norm(url: str) -> str:
    raw = str(url or "").strip()
    if not raw:
        return ""
    m = re.search(r"/p/([^/?#]+)", raw)
    if not m:
        return ""
    return normalize_title(urllib.parse.unquote(m.group(1)))


def _extract_first_heading(body: str) -> str:
    for line in body.splitlines()[:30]:
        s = line.strip()
        if not s:
            continue
        m = re.match(r"^#{1,3}\s+(.+?)\s*#*\s*$", s)
        if m:
            txt = m.group(1)
            txt = re.sub(r"\[\[([^\]|]+)\|([^\]]+)\]\]", r"\2", txt)
            txt = re.sub(r"\[\[([^\]]+)\]\]", r"\1", txt)
            txt = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", txt)
            txt = re.sub(r"[*_`]", "", txt)
            txt = re.sub(r"\s+", " ", txt).strip()
            if len(txt) >= 4:
                return txt[:160]
    return ""


def _sig_tokens(text: str) -> set[str]:
    return {
        tok for tok in normalize_title(text).split()
        if len(tok) >= 3 and tok not in _MATCH_STOPWORDS
    }


def _scan_vault_published_archive(force: bool = False) -> list[dict[str, Any]]:
    """Read lightweight metadata from 03_Outputs/Substack/Published/ as a match supplement."""
    now = time.time()
    if not force and _PUB_ARCHIVE_CACHE["data"] and (now - _PUB_ARCHIVE_CACHE["t"]) < 120:
        return _PUB_ARCHIVE_CACHE["data"]
    if not os.path.isdir(SUBSTACK_PUBLISHED_DIR):
        _PUB_ARCHIVE_CACHE["t"] = now
        _PUB_ARCHIVE_CACHE["data"] = []
        return []
    out: list[dict[str, Any]] = []
    try:
        entries = sorted(os.listdir(SUBSTACK_PUBLISHED_DIR))
    except OSError:
        return _PUB_ARCHIVE_CACHE["data"]
    for fn in entries:
        if not fn.endswith(".md") or fn.startswith("_") or fn == "README.md" or "(conflict " in fn:
            continue
        full = os.path.join(SUBSTACK_PUBLISHED_DIR, fn)
        if not os.path.isfile(full):
            continue
        try:
            with open(full, encoding="utf-8", errors="ignore") as f:
                raw = f.read(8000)
        except OSError:
            continue
        fm, body = parse_frontmatter(raw)
        status = str(fm.get("status") or "").strip().lower()
        date_m = re.match(r"^(\d{4}-\d{2}-\d{2})[-_]", fn)
        sub_url = str(fm.get("substack_url") or "").strip()
        if status != "published" and not date_m and not sub_url:
            continue
        heading = _extract_first_heading(body)
        title = str(fm.get("title") or "").strip() or heading or clean_filename_title(full)
        subtitle = str(fm.get("subtitle") or "").strip()
        pub_date = str(fm.get("published_date") or fm.get("created") or (date_m.group(1) if date_m else "")).strip()[:10]
        fmt = str(fm.get("format") or fm.get("content_type") or "article").strip().lower()
        if fmt == "essay":
            fmt = "article"
        out.append({
            "title": title,
            "heading": heading,
            "subtitle": subtitle,
            "date": pub_date,
            "url": sub_url,
            "format": fmt if fmt in FORMATS else "article",
            "source": "vault-archive",
            "vaultPublishedPath": _to_portable_path(full),
        })
    _PUB_ARCHIVE_CACHE["t"] = now
    _PUB_ARCHIVE_CACHE["data"] = out
    return out


def _match_live_published(item: dict[str, Any], candidates: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Match a pipeline item against live Substack posts & vault Published archive.

    Returns dict with keys: url, date, title, reason, confidence ('high' | 'fuzzy'), source.
    High confidence: canonical URL, exact normalized title, exact normalized first heading,
    exact normalized subtitle (>=24 chars), or exact 4+ word slug match.
    Fuzzy confidence: high title/heading similarity (>=0.78) or strong significant-token overlap.
    """
    item_fmt = str(item.get("format") or "article").lower()
    item_canon_url = _canon_url(item.get("substackUrl") or "")
    item_titles = [
        ("title", normalize_title(item.get("title") or "")),
        ("heading", normalize_title(item.get("docHeading") or "")),
    ]
    item_titles = [(k, v) for k, v in item_titles if len(v) >= 5]
    item_sub = normalize_title(item.get("subtitle") or "")

    # 1. Exact / High-confidence pass (prefer live Substack entries over vault-archive)
    for cand in candidates:
        cand_url = str(cand.get("url") or "").strip()
        cand_canon = _canon_url(cand_url)
        if item_canon_url and cand_canon and item_canon_url == cand_canon:
            return {
                "url": cand_url,
                "date": cand.get("date") or "",
                "title": cand.get("title") or "",
                "reason": "url",
                "confidence": "high",
                "source": cand.get("source") or "substack",
            }

    for cand in candidates:
        cand_fmt = str(cand.get("format") or cand.get("kind") or "article").lower()
        if cand_fmt == "note" and item_fmt != "note":
            continue
        cand_title = normalize_title(cand.get("title") or "")
        cand_heading = normalize_title(cand.get("heading") or "")
        cand_sub = normalize_title(cand.get("subtitle") or "")
        cand_slug = _url_slug_norm(cand.get("url") or "")

        for src_kind, it_t in item_titles:
            if cand_title and len(cand_title) >= 6 and it_t == cand_title:
                return {
                    "url": cand.get("url") or "",
                    "date": cand.get("date") or "",
                    "title": cand.get("title") or "",
                    "reason": src_kind,
                    "confidence": "high",
                    "source": cand.get("source") or "substack",
                }
            if cand_heading and len(cand_heading) >= 6 and it_t == cand_heading:
                return {
                    "url": cand.get("url") or "",
                    "date": cand.get("date") or "",
                    "title": cand.get("title") or "",
                    "reason": "heading",
                    "confidence": "high",
                    "source": cand.get("source") or "substack",
                }
            if cand_slug and len(cand_slug.split()) >= 4 and it_t == cand_slug:
                return {
                    "url": cand.get("url") or "",
                    "date": cand.get("date") or "",
                    "title": cand.get("title") or "",
                    "reason": "slug",
                    "confidence": "high",
                    "source": cand.get("source") or "substack",
                }

        if len(item_sub) >= 24 and cand_sub and item_sub == cand_sub:
            return {
                "url": cand.get("url") or "",
                "date": cand.get("date") or "",
                "title": cand.get("title") or "",
                "reason": "subtitle",
                "confidence": "high",
                "source": cand.get("source") or "substack",
            }

    # 2. Fuzzy pass (never auto-promoted; surfaced for 1-click user confirmation)
    best_fuzzy: tuple[float, dict[str, Any]] | None = None
    for cand in candidates:
        cand_fmt = str(cand.get("format") or cand.get("kind") or "article").lower()
        if cand_fmt == "note" and item_fmt != "note":
            continue
        cand_title = normalize_title(cand.get("title") or "")
        cand_slug = _url_slug_norm(cand.get("url") or "")
        cand_targets = [t for t in (cand_title, cand_slug) if len(t) >= 12]
        if not cand_targets:
            continue
        for _, it_t in item_titles:
            if len(it_t) < 12:
                continue
            it_toks = _sig_tokens(it_t)
            for ct in cand_targets:
                ratio = SequenceMatcher(None, it_t, ct).ratio()
                ct_toks = _sig_tokens(ct)
                overlap = it_toks & ct_toks
                min_toks = min(len(it_toks), len(ct_toks))
                max_toks = max(len(it_toks), len(ct_toks))
                tok_cov = (len(overlap) / min_toks) if min_toks else 0.0
                tok_jac = (len(overlap) / max_toks) if max_toks else 0.0
                is_match = (ratio >= 0.78) or (len(overlap) >= 4 and tok_cov >= 0.72 and tok_jac >= 0.50)
                if is_match:
                    score = max(ratio, (tok_cov + tok_jac) / 2.0)
                    if best_fuzzy is None or score > best_fuzzy[0]:
                        best_fuzzy = (score, {
                            "url": cand.get("url") or "",
                            "date": cand.get("date") or "",
                            "title": cand.get("title") or "",
                            "reason": "similar title",
                            "confidence": "fuzzy",
                            "source": cand.get("source") or "substack",
                        })
    return best_fuzzy[1] if best_fuzzy else None


def _atomic_write_json(path: str, payload: dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}.{threading.get_ident()}"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _atomic_write_text(path: str, content: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}.{threading.get_ident()}"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _clean_yaml_scalar(val: Any) -> str:
    """Strip CR/LF so single-line YAML frontmatter scalars cannot break or inject keys."""
    return re.sub(r"[\r\n]+", " ", str(val or "")).strip()


def _load_manager() -> dict[str, Any]:
    if os.path.isfile(MANAGER_FILE):
        try:
            with open(MANAGER_FILE, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                for k, v in DEFAULT_CONFIG.items():
                    data.setdefault(k, json.loads(json.dumps(v)))
                return data
        except (OSError, ValueError):
            pass
    return json.loads(json.dumps(DEFAULT_CONFIG))


def _save_manager(data: dict[str, Any]) -> None:
    _atomic_write_json(MANAGER_FILE, data)


def _load_syndication() -> dict[str, Any]:
    if os.path.isfile(SYNDICATION_FILE):
        try:
            with open(SYNDICATION_FILE, encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict) and isinstance(d.get("posts"), dict):
                return d
        except (OSError, ValueError):
            pass
    return {"version": 1, "posts": {}}


def _save_syndication(data: dict[str, Any]) -> None:
    _atomic_write_json(SYNDICATION_FILE, data)


def _section_name_by_substack_id(cfg: dict[str, Any], sec_id: Any, kind: str) -> str:
    if kind == "note":
        return "Notes"
    if sec_id is not None:
        for s in cfg.get("sections", []):
            if s.get("substackSectionId") == sec_id:
                return s["name"]
    return "General"


def _status_to_stage(status: str) -> str:
    s = (status or "").strip().lower()
    if s in STAGES:
        return s
    if s in ("done", "complete", "finished", "off-substack", "non-substack"):
        return "completed"
    if s in ("draft", "in-progress", "wip", "recorded"):
        return "drafting"
    if s in ("seed", "backlog"):
        return "idea"
    return "drafting"


def _slugify_filename(title: str) -> str:
    cleaned = re.sub(r"^\([A-Z]+\)\s*(?:-\s*)?", "", title).strip()
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", cleaned).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:90] or f"Substack Draft {datetime.date.today().isoformat()}"


def _to_portable_path(path: str) -> str:
    """Convert any machine-specific vault or Drive path to a portable relative path.

    Vault notes -> POSIX relative path inside the vault (e.g. '03_Outputs/Substack/...')
    External Drive spokes -> 'drive:<relative path>'
    """
    raw = str(path or "").strip()
    if not raw:
        return ""
    if raw.startswith("drive:"):
        return raw
    norm = raw.replace("\\", "/")
    if not norm.startswith("/"):
        return norm.lstrip("./")

    # Strip known vault root prefixes across synced machines
    for prefix in (
        VAULT.replace("\\", "/").rstrip("/") + "/",
        os.path.expanduser("~/Write").replace("\\", "/").rstrip("/") + "/",
        os.path.expanduser("~/Drive/W/Write").replace("\\", "/").rstrip("/") + "/",
    ):
        if norm.startswith(prefix):
            return norm[len(prefix):]

    # Generic fallback for any .../W/Write/<rel>
    m = re.search(r"/W/Write/(.+)$", norm)
    if m:
        return m.group(1)

    # External Drive spokes outside vault root
    drive_prefixes = [os.path.expanduser("~/Drive").replace("\\", "/").rstrip("/") + "/"]
    if DRIVE_ROOT:
        drive_prefixes.insert(0, DRIVE_ROOT.replace("\\", "/").rstrip("/") + "/")
    for dprefix in drive_prefixes:
        if norm.startswith(dprefix):
            return "drive:" + norm[len(dprefix):]

    m_drive = re.search(r"/Google Drive/(.+)$", norm)
    if m_drive:
        return "drive:" + m_drive.group(1)

    return raw


def _resolve_portable_path(path: str) -> str:
    """Resolve a portable or legacy absolute path to this machine's local filesystem path."""
    raw = str(path or "").strip()
    if not raw:
        return ""
    portable = _to_portable_path(raw)
    if portable.startswith("drive:"):
        if not DRIVE_ROOT:
            return ""
        return os.path.join(DRIVE_ROOT, portable[len("drive:"):])
    if not portable.startswith("/"):
        return os.path.join(VAULT, portable)
    return raw


def _queue_group_for_rel(rel_path: str) -> str:
    rel = _to_portable_path(rel_path)
    prefix = "03_Outputs/Substack/"
    if not rel.startswith(prefix):
        return "Active"
    sub = rel[len(prefix):]
    if "/" not in sub:
        return "Active"
    return os.path.dirname(sub)


def _is_blocked_rel(rel_path: str) -> bool:
    rel = _to_portable_path(rel_path).lstrip("/")
    if rel.startswith("drive:"):
        rel = rel[len("drive:"):].lstrip("/")
    return is_sensitive_rel_path(rel)


def _validate_local_note_path(raw_path: str, *, require_note_ext: bool = False) -> tuple[str | None, str | None, int]:
    """Resolve symlinks/traversals first, then enforce vault boundary & privacy firewall.

    Returns (real_path, error_message, http_status).
    """
    if not raw_path or "\x00" in raw_path:
        return None, "File not found or blocked", 404
    resolved = _resolve_portable_path(raw_path)
    if not resolved or not os.path.isfile(resolved):
        return None, "File not found", 404
    real_target = os.path.realpath(resolved)
    roots = [os.path.realpath(VAULT)]
    if DRIVE_ROOT:
        roots.append(os.path.realpath(DRIVE_ROOT))

    matched_root = ""
    for root in roots:
        if real_target.startswith(root + os.sep):
            matched_root = root
            break
    if not matched_root:
        return None, "Path outside vault", 403

    rel_from_root = os.path.relpath(real_target, matched_root).replace(os.sep, "/")
    if is_sensitive_rel_path(rel_from_root):
        return None, "File not found or blocked", 403

    if require_note_ext:
        ext = os.path.splitext(real_target)[1].lower()
        if ext not in ALLOWED_OPEN_EXTS:
            return None, "Unsupported local file type", 403

    return real_target, None, 200


def _resolve_source_note_wikilink(fm: dict[str, Any]) -> str:
    """Resolve first [[wikilink]] in frontmatter source_notes to a portable vault path."""
    src_notes = fm.get("source_notes")
    if isinstance(src_notes, str):
        src_notes = [src_notes]
    if not isinstance(src_notes, list):
        return ""
    for entry in src_notes:
        m = re.search(r"\[\[([^\]|#]+)", str(entry or ""))
        if not m:
            continue
        stem = m.group(1).strip()
        if not stem:
            continue
        for folder in (
            "02_Creation/Concepts_&_Themes/Pages",
            "02_Creation/Podcast_Prep",
            "05_Knowledge_Base/Permanent Notes",
            "01_Inbox/Quick_Captures",
        ):
            cand = os.path.join(VAULT, folder, f"{stem}.md")
            if os.path.isfile(cand):
                return f"{folder}/{stem}.md"
    return ""


def _sync_upstream_source(source_path: str, stage: str, substack_url: str = "", published_date: str = "") -> None:
    """Back-sync substack_status (+ substack_url/date on publish) to upstream Pages/ source note."""
    if not source_path:
        return
    portable = _to_portable_path(source_path)
    if portable.startswith("drive:") or _is_blocked_rel(portable):
        return
    if not portable.startswith(("02_Creation/", "05_Knowledge_Base/Permanent Notes/", "01_Inbox/")):
        return
    abs_path = os.path.realpath(_resolve_portable_path(portable))
    if not abs_path.startswith(VAULT + os.sep) or not os.path.isfile(abs_path):
        return

    status_map = {
        "idea": "idea",
        "outline": "outline",
        "drafting": "draft",
        "ready": "ready",
        "scheduled": "scheduled",
        "published": "published",
        "completed": "skipped",
        "archived": "archived",
    }
    sub_status = status_map.get((stage or "").lower())
    if not sub_status:
        return

    try:
        with open(abs_path, encoding="utf-8") as f:
            raw = f.read()
    except OSError:
        return

    pub_date_val = (published_date or "").strip()[:10] or datetime.date.today().isoformat()
    m = re.match(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", raw, re.DOTALL)
    if not m:
        stem = os.path.splitext(os.path.basename(abs_path))[0]
        new_lines = [
            f'title: "{stem.replace(chr(34), chr(39))}"',
            "type: concept",
            "status: active",
            f"substack_status: {sub_status}",
        ]
        if substack_url:
            new_lines.append(f'substack_url: "{substack_url}"')
        if sub_status == "published":
            new_lines.append(f"substack_published_date: {pub_date_val}")
        new_lines.append(f"updated: {datetime.date.today().isoformat()}")
        _atomic_write_text(abs_path, "---\n" + "\n".join(new_lines) + "\n---\n\n" + raw)
        return
    lines = m.group(1).splitlines()
    body = raw[m.end():]
    orig_lines = list(lines)

    def set_kv(key: str, val: str) -> None:
        clean = _clean_yaml_scalar(val)
        quoted = clean
        if any(c in clean for c in (":", "#", '"', "'")) or clean == "":
            escaped = clean.replace('"', '\\"')
            quoted = f'"{escaped}"'
        pattern = re.compile(rf"^{re.escape(key)}\s*:")
        for idx, ln in enumerate(lines):
            if pattern.match(ln):
                lines[idx] = f"{key}: {quoted}"
                return
        lines.append(f"{key}: {quoted}")

    set_kv("substack_status", sub_status)
    if substack_url:
        set_kv("substack_url", substack_url)
    if sub_status == "published":
        if published_date or not any(re.match(r"^substack_published_date\s*:\s*\S+", ln) for ln in lines):
            set_kv("substack_published_date", pub_date_val)
    set_kv("updated", datetime.date.today().isoformat())

    if lines != orig_lines:
        _atomic_write_text(abs_path, "---\n" + "\n".join(lines) + "\n---\n" + body)


def _update_vault_frontmatter(path: str, updates: dict[str, Any]) -> None:
    """Safely update YAML frontmatter keys in a vault draft while keeping body intact."""
    abs_path = _resolve_portable_path(path)
    if not abs_path or not os.path.isfile(abs_path):
        return
    # Safety guard: only write inside 03_Outputs/Substack/
    real_drafts = os.path.realpath(SUBSTACK_DRAFTS_DIR)
    real_target = os.path.realpath(abs_path)
    if not real_target.startswith(real_drafts + os.sep):
        return
    try:
        with open(real_target, encoding="utf-8") as f:
            raw = f.read()
    except OSError:
        return

    m = re.match(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", raw, re.DOTALL)
    if not m:
        st_raw = str(updates.get("stage", "drafting"))
        title_clean = _clean_yaml_scalar(updates.get("title", "")).replace('"', "'")
        fm_lines = [
            f'title: "{title_clean}"',
            "type: output",
            "target: substack",
            f'status: {"draft" if st_raw == "drafting" else st_raw}',
            f'updated: {datetime.date.today().isoformat()}',
        ]
        if st_raw == "completed":
            fm_lines.append("substack_status: skipped")
            if str(updates.get("completedDate") or "").strip():
                fm_lines.append(f'completed_date: "{_clean_yaml_scalar(updates.get("completedDate"))[:10]}"')
            if str(updates.get("completedDestination") or "").strip():
                dest_clean = _clean_yaml_scalar(updates.get("completedDestination")).replace('"', '\\"')
                fm_lines.append(f'completed_destination: "{dest_clean}"')
        new_raw = "---\n" + "\n".join(fm_lines) + "\n---\n\n" + raw
        _atomic_write_text(real_target, new_raw)
        return

    fm_text = m.group(1)
    body = raw[m.end():]
    lines = fm_text.splitlines()

    def set_kv(key: str, val: str) -> None:
        clean = _clean_yaml_scalar(val)
        quoted = clean
        if any(c in clean for c in (":", "#", '"', "'")) or clean == "":
            escaped = clean.replace('"', '\\"')
            quoted = f'"{escaped}"'
        pattern = re.compile(rf"^{re.escape(key)}\s*:")
        for idx, ln in enumerate(lines):
            if pattern.match(ln):
                lines[idx] = f"{key}: {quoted}"
                return
        lines.append(f"{key}: {quoted}")

    stage_map = {
        "idea": "idea",
        "outline": "outline",
        "drafting": "draft",
        "ready": "ready",
        "scheduled": "scheduled",
        "published": "published",
        "completed": "completed",
        "archived": "archived",
    }
    if "title" in updates:
        set_kv("title", str(updates["title"]))
    if "subtitle" in updates:
        set_kv("subtitle", str(updates["subtitle"]))
    if "stage" in updates:
        st_val = str(updates["stage"])
        mapped_status = stage_map.get(st_val, "draft")
        set_kv("status", mapped_status)
        if st_val == "completed":
            set_kv("substack_status", "skipped")
        elif any(re.match(r"^substack_status\s*:", ln) for ln in lines):
            set_kv("substack_status", mapped_status)
    if "pillar" in updates:
        set_kv("pillar", str(updates["pillar"]))
    if "section" in updates:
        set_kv("newsletter_section", str(updates["section"]))
    if "format" in updates:
        set_kv("content_type", str(updates["format"]))
    if "ndaa" in updates:
        set_kv("ndaa", str(updates["ndaa"]))
    if "substackUrl" in updates:
        u_val = str(updates["substackUrl"])
        is_live_u = "/p/" in u_val or "substack.com/@" in u_val
        if is_live_u or any(re.match(r"^substack_url\s*:", ln) for ln in lines):
            set_kv("substack_url", u_val)
        else:
            set_kv("substack_draft_url", u_val)
    if "publishedDate" in updates and str(updates["publishedDate"] or "").strip():
        set_kv("published_date", str(updates["publishedDate"]).strip()[:10])
    if "completedDate" in updates and str(updates["completedDate"] or "").strip():
        set_kv("completed_date", str(updates["completedDate"]).strip()[:10])
    if "completedDestination" in updates:
        dest_val = str(updates["completedDestination"] or "").strip()
        if dest_val or any(re.match(r"^completed_destination\s*:", ln) for ln in lines):
            set_kv("completed_destination", dest_val)
    if "targetDate" in updates:
        set_kv("target_date", str(updates["targetDate"]))
    set_kv("updated", datetime.date.today().isoformat())

    new_raw = "---\n" + "\n".join(lines) + "\n---\n" + body
    _atomic_write_text(real_target, new_raw)


def _default_pillar_name(cfg: dict[str, Any] | None = None) -> str:
    pillars = (cfg or {}).get("pillars") if isinstance(cfg, dict) else None
    if isinstance(pillars, list):
        for p in pillars:
            if isinstance(p, dict) and str(p.get("name") or "").strip():
                return str(p["name"]).strip()
    return DEFAULT_CONFIG["pillars"][0]["name"]


def _default_section_name(cfg: dict[str, Any] | None = None, fmt: str = "article") -> str:
    sections = (cfg or {}).get("sections") if isinstance(cfg, dict) else None
    return infer_section("", fmt, sections=sections if isinstance(sections, list) else DEFAULT_CONFIG["sections"])


def _configured_lenses(cfg: dict[str, Any] | None = None) -> list[str]:
    raw = (cfg or {}).get("lenses") if isinstance(cfg, dict) else None
    if isinstance(raw, list):
        cleaned = [str(x).strip() for x in raw if str(x).strip()]
        if cleaned:
            return cleaned
    return list(NDAA_STAGES)


def _create_vault_draft(item: dict[str, Any], cfg: dict[str, Any] | None = None) -> str:
    """Copy-and-compile a Substack draft .md inside 03_Outputs/Substack/ (or Queue/).

    If item['sourcePath'] points to an existing vault note (e.g. Concepts_&_Themes/Pages/),
    preserves its full body and topical metadata instead of creating an empty skeleton,
    and returns a portable vault-relative path.
    """
    stage = str(item.get("stage") or "outline").lower()
    src_portable = _to_portable_path(str(item.get("sourcePath") or ""))
    src_abs = _resolve_portable_path(src_portable) if src_portable else ""

    src_fm: dict[str, Any] = {}
    src_body = ""
    if src_abs and os.path.isfile(src_abs) and not _is_blocked_rel(src_portable):
        try:
            with open(src_abs, encoding="utf-8", errors="ignore") as sf:
                src_fm, src_body = parse_frontmatter(sf.read())
        except OSError:
            src_fm, src_body = {}, ""

    # Route queued/outlined items from source notes into Queue/ (using optional seriesRoutes tag mapping)
    if stage in ("idea", "outline") and src_portable:
        src_tags_low = {str(t).lower() for t in (src_fm.get("tags") or []) if isinstance(src_fm.get("tags"), list)}
        series_routes = (cfg or {}).get("seriesRoutes") if isinstance(cfg, dict) else {}
        routed_folder = "Standalone"
        if isinstance(series_routes, dict):
            for tag_key, folder_name in series_routes.items():
                clean_folder = re.sub(r'[<>:"/\\|?*\x00-\x1f.]', "", str(folder_name or "")).strip()
                if clean_folder and str(tag_key or "").strip().lower() in src_tags_low:
                    routed_folder = clean_folder
                    break
        subdir = os.path.join(SUBSTACK_QUEUE_DIR, routed_folder)
    else:
        subdir = SUBSTACK_DRAFTS_DIR

    os.makedirs(subdir, exist_ok=True)
    base = _slugify_filename(item.get("title") or "Untitled Draft")
    dest = os.path.join(subdir, f"{base}.md")
    counter = 2
    while os.path.exists(dest):
        dest = os.path.join(subdir, f"{base} ({counter}).md")
        counter += 1

    today = datetime.date.today().isoformat()
    now_id = datetime.datetime.now().strftime("%Y%m%d%H%M")
    title = _clean_yaml_scalar(item.get("title") or src_fm.get("title") or "Untitled").replace('"', '\\"')
    subtitle = _clean_yaml_scalar(item.get("subtitle") or src_fm.get("subtitle") or "").replace('"', '\\"')
    summary = _clean_yaml_scalar(src_fm.get("summary") or item.get("subtitle") or extract_excerpt(src_body, 180) or "").replace('"', '\\"')
    pillar = _clean_yaml_scalar(item.get("pillar") or _default_pillar_name(cfg)).replace('"', '\\"')
    fmt = _clean_yaml_scalar(item.get("format") or "article")
    section = _clean_yaml_scalar(item.get("section") or _default_section_name(cfg, fmt)).replace('"', '\\"')
    ndaa = _clean_yaml_scalar(item.get("ndaa") or "").replace('"', '\\"')
    audience = _clean_yaml_scalar(item.get("audience") or src_fm.get("audience") or "").replace('"', '\\"')
    target_date_val = _clean_yaml_scalar(item.get("targetDate") or "").replace('"', '\\"')
    substack_url_val = _clean_yaml_scalar(item.get("substackUrl") or "").replace('"', '\\"')
    src_note_name = _clean_yaml_scalar(os.path.splitext(os.path.basename(src_abs))[0] if src_abs else "")
    notes_text = str(item.get("notes") or "").strip()

    status_val = "completed" if stage == "completed" else ("outline" if stage in ("idea", "outline") else "draft")
    completed_date_val = _clean_yaml_scalar(item.get("completedDate") or "").replace('"', '\\"')
    completed_dest_val = _clean_yaml_scalar(item.get("completedDestination") or "").replace('"', '\\"')
    format_val = "podcast" if fmt == "podcast" else "essay"
    tag_map = {
        "article": "substack-essay",
        "note": "substack-note",
        "podcast": "substack-podcast",
        "video": "substack-video",
        "live": "substack-live",
    }
    tags = [tag_map.get(fmt, "substack-essay")]
    if isinstance(src_fm.get("tags"), list):
        for t in src_fm["tags"]:
            ts = str(t).strip()
            if ts and ts.lower() != "null" and ts not in tags:
                tags.append(ts)
    if ndaa and f"lens-{ndaa.lower()}" not in {t.lower() for t in tags} and f"ndaa-{ndaa.lower()}" not in {t.lower() for t in tags}:
        tags.append(f"lens-{ndaa.lower()}")

    lines = [
        "---",
        f'id: "{now_id}"',
        f'title: "{title}"',
        "type: output",
        f"format: {format_val}",
        f"content_type: {fmt}",
        f"status: {status_val}",
        "visibility: public",
        f'created: "{today}"',
        f'updated: "{today}"',
        f'summary: "{summary}"',
        "target: substack",
        f'subtitle: "{subtitle}"',
        f'pillar: "{pillar}"',
        f'ndaa: "{ndaa}"',
        f'newsletter_section: "{section}"',
        f'target_date: "{target_date_val}"',
        f'substack_url: "{substack_url_val}"',
        "workflow: write-first",
    ]
    if stage == "completed":
        lines.append("substack_status: skipped")
        if completed_date_val:
            lines.append(f'completed_date: "{completed_date_val}"')
        if completed_dest_val:
            lines.append(f'completed_destination: "{completed_dest_val}"')
    if audience:
        lines.insert(15, f'audience: "{audience}"')
    if src_note_name:
        lines.append("source_notes:")
        lines.append(f'  - "[[{src_note_name}]]"')
    else:
        lines.append("source_notes: []")
    lines.append("tags:")
    for t in tags[:8]:
        lines.append(f"  - {t}")
    lines.append("---")
    lines.append("")

    if src_body.strip():
        lines.append(src_body.lstrip("\n"))
    else:
        lines.append(f"# {item.get('title') or 'Untitled'}")
        lines.append("")
        if notes_text:
            lines.append(notes_text)
            lines.append("")
        if fmt == "podcast":
            lines.extend([
                "## Cold Open / Hook",
                "",
                "## Essential Question",
                "",
                "## Core Beats",
                "- ",
                "",
                "## Takeaway & CTA",
                "",
            ])
        elif fmt == "video":
            lines.extend([
                "## Visual Hook (0:00–0:20)",
                "",
                "## Demo / Walkthrough",
                "- ",
                "",
                "## Closing & Substack Link",
                "",
            ])
        elif fmt == "note":
            lines.extend([
                "## Core Observation (<= 250 words)",
                "",
            ])
        else:
            lines.extend([
                "## Opening Tension",
                "",
                "## Core Argument",
                "",
                "## Classroom / Practical Application",
                "",
                "## Closing Reflection",
                "",
            ])

    _atomic_write_text(dest, "\n".join(lines))
    if src_portable:
        _sync_upstream_source(src_portable, stage)
    return _to_portable_path(dest)


def _promote_item_to_active(item: dict[str, Any]) -> bool:
    """Move a queued draft from 03_Outputs/Substack/Queue/... up to 03_Outputs/Substack/ root."""
    rel = _to_portable_path(item.get("vaultPath") or "")
    if not rel.startswith("03_Outputs/Substack/Queue/"):
        return False
    src_abs = os.path.realpath(_resolve_portable_path(rel))
    real_queue = os.path.realpath(SUBSTACK_QUEUE_DIR)
    if not src_abs.startswith(real_queue + os.sep) or not os.path.isfile(src_abs):
        return False

    base_name = os.path.basename(src_abs)
    stem, ext = os.path.splitext(base_name)
    dest = os.path.join(SUBSTACK_DRAFTS_DIR, base_name)
    counter = 2
    while os.path.exists(dest):
        dest = os.path.join(SUBSTACK_DRAFTS_DIR, f"{stem} ({counter}){ext}")
        counter += 1

    shutil.move(src_abs, dest)
    new_rel = _to_portable_path(dest)
    item["vaultPath"] = new_rel
    item["queueGroup"] = "Active"
    if item.get("stage") in ("idea", "outline"):
        item["stage"] = "drafting"
    item["updatedAt"] = int(time.time())
    _update_vault_frontmatter(new_rel, item)
    if item.get("sourcePath"):
        _sync_upstream_source(item["sourcePath"], item["stage"], item.get("substackUrl") or "")
    return True


def _append_change_log(orig_rel: str, dest_rel: str, rationale: str) -> None:
    """Append a non-destructive move entry to 00_Context/change-log.md."""
    if not os.path.isfile(CHANGE_LOG_FILE):
        return
    today = datetime.date.today().isoformat()
    safe_reason = rationale.replace("|", "/").strip() or "Retired Substack draft via bnleez Press"
    block = (
        f"\n### bnleez Press Archive ({today})\n\n"
        "| Original Path | New Path | Rationale |\n"
        "| :--- | :--- | :--- |\n"
        f"| `{orig_rel}` | `{dest_rel}` | {safe_reason} |\n"
    )
    try:
        with open(CHANGE_LOG_FILE, encoding="utf-8") as f:
            existing = f.read()
        sep = "" if existing.endswith("\n") else "\n"
        _atomic_write_text(CHANGE_LOG_FILE, existing + sep + block)
    except OSError:
        pass


def _archive_item_files(item: dict[str, Any], reason: str = "") -> tuple[bool, str]:
    """Non-destructively retire a vault draft: mark status: archived, move to 04_Archive/, log move."""
    rel = _to_portable_path(item.get("vaultPath") or "")
    if not rel or not rel.startswith("03_Outputs/Substack/") or rel.startswith("03_Outputs/Substack/Published/"):
        return False, ""
    src_abs = os.path.realpath(_resolve_portable_path(rel))
    real_drafts = os.path.realpath(SUBSTACK_DRAFTS_DIR)
    real_pub = os.path.realpath(SUBSTACK_PUBLISHED_DIR)
    if (
        not src_abs.startswith(real_drafts + os.sep)
        or src_abs.startswith(real_pub + os.sep)
        or not os.path.isfile(src_abs)
    ):
        return False, ""

    # Mark frontmatter status: archived before moving (while still inside 03_Outputs/Substack/)
    _update_vault_frontmatter(rel, {"stage": "archived"})

    os.makedirs(SUBSTACK_RETIRED_DIR, exist_ok=True)
    base_name = os.path.basename(src_abs)
    stem, ext = os.path.splitext(base_name)
    dest = os.path.join(SUBSTACK_RETIRED_DIR, base_name)
    counter = 2
    while os.path.exists(dest):
        dest = os.path.join(SUBSTACK_RETIRED_DIR, f"{stem} ({counter}){ext}")
        counter += 1

    shutil.move(src_abs, dest)
    dest_rel = _to_portable_path(dest)
    rationale = reason.strip() or f'Retired Substack draft "{item.get("title") or stem}" via bnleez Press'
    _append_change_log(rel, dest_rel, rationale)
    if item.get("sourcePath"):
        _sync_upstream_source(item["sourcePath"], "archived", "")
    return True, dest_rel


def _normalize_and_dedupe_manager(cfg: dict[str, Any]) -> bool:
    """Migrate absolute paths to portable vault-relative paths and deduplicate cross-PC items."""
    changed = False
    items = cfg.get("items") or []
    deduped: list[dict[str, Any]] = []
    seen_by_vault: dict[str, dict[str, Any]] = {}

    for it in items:
        if not isinstance(it, dict):
            changed = True
            continue
        old_vp = str(it.get("vaultPath") or "")
        old_sp = str(it.get("sourcePath") or "")
        new_vp = _to_portable_path(old_vp) if old_vp else ""
        new_sp = _to_portable_path(old_sp) if old_sp else ""
        if new_vp != old_vp:
            it["vaultPath"] = new_vp
            changed = True
        if new_sp != old_sp:
            it["sourcePath"] = new_sp
            changed = True
        if new_vp:
            qg = _queue_group_for_rel(new_vp)
            if it.get("queueGroup") != qg:
                it["queueGroup"] = qg
                changed = True
            if str(it.get("id") or "").startswith("vault_"):
                stable_vid = f"vault_{hashlib.sha1(new_vp.encode('utf-8')).hexdigest()[:10]}"
                if it["id"] != stable_vid:
                    it["id"] = stable_vid
                    changed = True
            if new_vp in seen_by_vault:
                # Merge duplicate from another machine, preserving richer fields
                existing = seen_by_vault[new_vp]
                if int(it.get("updatedAt") or 0) > int(existing.get("updatedAt") or 0):
                    for k in ("title", "subtitle", "stage", "format", "pillar", "section", "ndaa", "targetDate", "publishedDate", "completedDate", "completedDestination", "substackUrl", "notes", "wordCount", "updatedAt"):
                        if it.get(k):
                            existing[k] = it[k]
                for dict_k in ("checklist", "spinoffs"):
                    if isinstance(it.get(dict_k), dict):
                        existing.setdefault(dict_k, {}).update({k: v for k, v in it[dict_k].items() if v})
                if it.get("sourcePath") and not existing.get("sourcePath"):
                    existing["sourcePath"] = it["sourcePath"]
                changed = True
                continue
            seen_by_vault[new_vp] = it
        deduped.append(it)

    if len(deduped) != len(items):
        cfg["items"] = deduped
        changed = True
    return changed


def _sync_vault_drafts_into_state(cfg: dict[str, Any]) -> bool:
    """Recursively sync every draft .md in 03_Outputs/Substack/ (incl. Queue/, excl. Published/About)."""
    if not os.path.isdir(SUBSTACK_DRAFTS_DIR):
        return False
    changed = False
    by_path = {_to_portable_path(it.get("vaultPath") or ""): it for it in cfg["items"] if it.get("vaultPath")}

    for dirpath, dirnames, filenames in os.walk(SUBSTACK_DRAFTS_DIR):
        dirnames[:] = sorted(
            d for d in dirnames
            if not d.startswith(".") and d not in SKIP_SUBSTACK_DIRS
        )
        for fn in sorted(filenames):
            if not fn.endswith(".md") or fn.startswith("_") or fn == "README.md" or "(conflict " in fn:
                continue
            full = os.path.join(dirpath, fn)
            if not os.path.isfile(full):
                continue
            rel = _to_portable_path(full)
            queue_group = _queue_group_for_rel(rel)
            try:
                mtime = int(os.path.getmtime(full))
                with open(full, encoding="utf-8", errors="ignore") as f:
                    raw = f.read(24000)
            except OSError:
                continue

            fm, body = parse_frontmatter(raw)
            if str(fm.get("visibility") or "").strip().lower() == "restricted":
                continue
            raw_status = str(fm.get("status") or "").strip().lower()
            if raw_status in ("archived", "retired"):
                continue
            doc_heading = _extract_first_heading(body)
            title = str(fm.get("title") or "").strip() or doc_heading or clean_filename_title(full)
            subtitle = str(fm.get("subtitle") or "").strip()
            tags = [str(t) for t in fm["tags"]] if isinstance(fm.get("tags"), list) else []
            blob = (title + " " + subtitle + " " + body[:1500]).lower()
            fmt = str(fm.get("content_type") or "").strip().lower()
            if fmt not in FORMATS:
                fmt = infer_format("Substack Drafts", len(body.split()), blob, tags)
            pillar = str(fm.get("pillar") or "").strip() or infer_pillar(blob, tags, pillars=cfg.get("pillars"))
            section = str(fm.get("newsletter_section") or "").strip() or infer_section(pillar, fmt, sections=cfg.get("sections"))
            ndaa = str(fm.get("ndaa") or "").strip() or infer_ndaa(blob, tags, lenses=_configured_lenses(cfg))
            default_status = "outline" if queue_group != "Active" else "draft"
            stage = _status_to_stage(str(fm.get("status") or default_status))
            draft_url = str(fm.get("substack_draft_url") or fm.get("substack_url") or "").strip()
            target_date = str(fm.get("target_date") or "").strip()
            pub_date = str(fm.get("published_date") or fm.get("substack_published_date") or "").strip()[:10]
            comp_date = str(fm.get("completed_date") or "").strip()[:10]
            comp_dest = str(fm.get("completed_destination") or fm.get("disposition") or "").strip()
            src_rel = _resolve_source_note_wikilink(fm)
            wc = len(body.split())

            if rel not in by_path:
                item_id = f"vault_{hashlib.sha1(rel.encode('utf-8')).hexdigest()[:10]}"
                item = {
                    "id": item_id,
                    "title": title,
                    "docHeading": doc_heading,
                    "subtitle": subtitle,
                    "stage": stage,
                    "format": fmt,
                    "pillar": pillar,
                    "section": section,
                    "ndaa": ndaa,
                    "targetDate": target_date,
                    "publishedDate": pub_date,
                    "completedDate": comp_date,
                    "completedDestination": comp_dest,
                    "substackUrl": draft_url,
                    "vaultPath": rel,
                    "queueGroup": queue_group,
                    "sourcePath": src_rel,
                    "notes": extract_excerpt(body, 320),
                    "wordCount": wc,
                    "checklist": {},
                    "createdAt": str(fm.get("created") or datetime.date.today().isoformat()),
                    "updatedAt": mtime,
                }
                cfg["items"].append(item)
                by_path[rel] = item
                changed = True
            else:
                existing = by_path[rel]
                if existing.get("wordCount") != wc:
                    existing["wordCount"] = wc
                    changed = True
                if existing.get("queueGroup") != queue_group:
                    existing["queueGroup"] = queue_group
                    changed = True
                if doc_heading and existing.get("docHeading") != doc_heading:
                    existing["docHeading"] = doc_heading
                    changed = True
                if subtitle and not existing.get("subtitle"):
                    existing["subtitle"] = subtitle
                    changed = True
                if pub_date and not existing.get("publishedDate"):
                    existing["publishedDate"] = pub_date
                    changed = True
                if comp_date and not existing.get("completedDate"):
                    existing["completedDate"] = comp_date
                    changed = True
                if comp_dest and not existing.get("completedDestination"):
                    existing["completedDestination"] = comp_dest
                    changed = True
                if src_rel and not existing.get("sourcePath"):
                    existing["sourcePath"] = src_rel
                    changed = True
                if draft_url and not existing.get("substackUrl"):
                    existing["substackUrl"] = draft_url
                    changed = True
    return changed


def _build_full_state(force_sync: bool = False) -> dict[str, Any]:
    with _STATE_LOCK:
        cfg = _load_manager()
        dirty = _normalize_and_dedupe_manager(cfg)
        if _sync_vault_drafts_into_state(cfg):
            dirty = True
        if dirty:
            _save_manager(cfg)
        synd = _load_syndication()
        pub_url = str(cfg.get("publicationUrl") or DEFAULT_CONFIG["publicationUrl"]).strip().rstrip("/")
        extra_scan_dirs = cfg.get("extraScanDirs") if isinstance(cfg.get("extraScanDirs"), list) else []

    live = fetch_substack(force=force_sync, publication_url=pub_url)

    # Enrich published posts with pillar, section, ndaa, and syndication share marks
    pub_meta = cfg.get("publishedMeta") or {}
    synd_posts = synd.get("posts") or {}
    enriched_published: list[dict[str, Any]] = []
    pillar_counts: dict[str, int] = {}
    section_counts: dict[str, int] = {}
    format_counts: dict[str, int] = {}
    ndaa_counts: dict[str, int] = {}
    recent_pillar_counts: dict[str, int] = {}
    recent_format_counts: dict[str, int] = {}

    cutoff_30d = time.time() - 30 * 86400

    for p in live.get("published", []):
        url = p.get("url") or ""
        meta = pub_meta.get(url) or {}
        title = p.get("title") or "Untitled"
        subtitle = p.get("subtitle") or ""
        kind = p.get("kind") or "article"
        blob = (title + " " + subtitle).lower()

        pillar = meta.get("pillar") or infer_pillar(blob, [], pillars=cfg.get("pillars"))
        section = meta.get("section") or _section_name_by_substack_id(cfg, p.get("sectionId"), kind)
        ndaa = meta.get("ndaa") or infer_ndaa(blob, [], lenses=_configured_lenses(cfg))
        shares = synd_posts.get(url) or {}

        enriched = {
            "id": f"pub_{hashlib.sha1((url or title).encode('utf-8')).hexdigest()[:10]}",
            "title": title,
            "subtitle": subtitle,
            "date": p.get("date") or "",
            "ts": p.get("ts") or 0,
            "format": meta.get("format") or kind,
            "pillar": pillar,
            "section": section,
            "ndaa": ndaa,
            "url": url,
            "shares": shares,
            "taggedManually": bool(meta),
        }
        enriched_published.append(enriched)

        pillar_counts[pillar] = pillar_counts.get(pillar, 0) + 1
        section_counts[section] = section_counts.get(section, 0) + 1
        format_counts[enriched["format"]] = format_counts.get(enriched["format"], 0) + 1
        if ndaa:
            ndaa_counts[ndaa] = ndaa_counts.get(ndaa, 0) + 1
        if enriched["ts"] >= cutoff_30d:
            recent_pillar_counts[pillar] = recent_pillar_counts.get(pillar, 0) + 1
            recent_format_counts[enriched["format"]] = recent_format_counts.get(enriched["format"], 0) + 1

    # Combine live Substack posts with vault Published/ archive as match candidates
    vault_pub_archive = _scan_vault_published_archive(force=force_sync)
    live_canon_urls = {_canon_url(p.get("url") or "") for p in enriched_published if p.get("url")}
    live_norm_titles = {normalize_title(p.get("title") or "") for p in enriched_published if p.get("title")}
    match_candidates: list[dict[str, Any]] = list(enriched_published)
    for vp in vault_pub_archive:
        vp_cu = _canon_url(vp.get("url") or "")
        vp_nt = normalize_title(vp.get("title") or "")
        if (vp_cu and vp_cu in live_canon_urls) or (vp_nt and vp_nt in live_norm_titles):
            continue
        match_candidates.append(vp)

    # Reconcile pipeline items against live Substack posts & vault Published archive
    existing_titles = {normalize_title(p["title"]) for p in match_candidates if p.get("title")}
    existing_paths: set[str] = set()
    response_items: list[dict[str, Any]] = []
    auto_reconciled: list[dict[str, Any]] = []
    files_to_sync: list[tuple[str, str, dict[str, Any]]] = []

    with _STATE_LOCK:
        cfg = _load_manager()
        reconcile_dirty = False
        for it in cfg.get("items", []):
            existing_titles.add(normalize_title(it.get("title", "")))
            if it.get("docHeading"):
                existing_titles.add(normalize_title(it["docHeading"]))
            for pkey in ("vaultPath", "sourcePath"):
                val = it.get(pkey)
                if val:
                    existing_paths.add(val)
                    existing_paths.add(_to_portable_path(val))
                    existing_paths.add(_resolve_portable_path(val))

            if it.get("stage") == "completed":
                response_items.append(dict(it))
                continue

            matched = _match_live_published(it, match_candidates)

            if it.get("stage") == "published":
                if matched:
                    updated_pub_meta = False
                    if matched.get("date") and not it.get("publishedDate"):
                        it["publishedDate"] = matched["date"]
                        updated_pub_meta = True
                    cur_url = str(it.get("substackUrl") or "")
                    if matched.get("url") and (not cur_url or "/publish/post/" in cur_url):
                        it["substackUrl"] = matched["url"]
                        updated_pub_meta = True
                    if updated_pub_meta:
                        reconcile_dirty = True
                        files_to_sync.append((it.get("vaultPath") or "", it.get("sourcePath") or "", dict(it)))
                item_copy = dict(it)
                if matched:
                    item_copy["livePost"] = {
                        "url": matched.get("url") or it.get("substackUrl") or "",
                        "date": matched.get("date") or it.get("publishedDate") or "",
                        "title": matched.get("title") or it.get("title") or "",
                        "source": matched.get("source") or "substack",
                    }
                response_items.append(item_copy)
            else:
                if matched and matched.get("confidence") == "high" and not it.get("ignoreAutoPublish"):
                    # Unambiguous live Substack match -> auto-promote to Published
                    it["stage"] = "published"
                    if matched.get("url"):
                        it["substackUrl"] = matched["url"]
                    if matched.get("date"):
                        it["publishedDate"] = matched["date"]
                    it["autoPublished"] = True
                    it["autoPublishedReason"] = matched.get("reason") or "match"
                    it["autoPublishedAt"] = int(time.time())
                    it["updatedAt"] = int(time.time())
                    reconcile_dirty = True
                    files_to_sync.append((it.get("vaultPath") or "", it.get("sourcePath") or "", dict(it)))
                    auto_reconciled.append({
                        "id": it.get("id") or "",
                        "title": it.get("title") or "",
                        "liveTitle": matched.get("title") or "",
                        "url": matched.get("url") or "",
                        "date": matched.get("date") or "",
                        "reason": matched.get("reason") or "",
                    })
                    item_copy = dict(it)
                    item_copy["livePost"] = {
                        "url": matched.get("url") or "",
                        "date": matched.get("date") or "",
                        "title": matched.get("title") or "",
                        "source": matched.get("source") or "substack",
                    }
                    response_items.append(item_copy)
                else:
                    item_copy = dict(it)
                    if matched and (matched.get("url") or matched.get("date")):
                        item_copy["matchedPublished"] = {
                            "url": matched.get("url") or "",
                            "date": matched.get("date") or "",
                            "title": matched.get("title") or "",
                            "reason": matched.get("reason") or "match",
                            "confidence": matched.get("confidence") or "fuzzy",
                            "source": matched.get("source") or "substack",
                        }
                    response_items.append(item_copy)

        if reconcile_dirty:
            _save_manager(cfg)

    for vp, sp, snap in files_to_sync:
        if vp:
            _update_vault_frontmatter(vp, snap)
        if sp:
            _sync_upstream_source(sp, "published", str(snap.get("substackUrl") or ""), str(snap.get("publishedDate") or ""))

    # Scan Open Brain (cached for 2 min unless forced)
    now = time.time()
    if force_sync or _BRAIN_CACHE["data"] is None or (now - _BRAIN_CACHE["t"]) > 120:
        brain = scan_open_brain(
            vault_path=VAULT,
            topics_path=DEFAULT_TOPICS,
            existing_titles=existing_titles,
            existing_paths=existing_paths,
            dismissed_ids=set(cfg.get("dismissedSuggestions") or []),
            pillar_counts=recent_pillar_counts or pillar_counts,
            format_counts=recent_format_counts or format_counts,
            limit=80,
            drive_root=DRIVE_ROOT,
            extra_dirs=extra_scan_dirs,
            pillars=cfg.get("pillars"),
            sections=cfg.get("sections"),
            lenses=_configured_lenses(cfg),
        )
        _BRAIN_CACHE["t"] = now
        _BRAIN_CACHE["data"] = brain
    else:
        # Filter cached suggestions against any newly promoted/dismissed items
        cached_brain = dict(_BRAIN_CACHE["data"])
        dismissed = set(cfg.get("dismissedSuggestions") or [])
        cached_brain["suggestions"] = [
            s for s in cached_brain.get("suggestions", [])
            if s["id"] not in dismissed
            and s.get("path") not in existing_paths
            and s.get("relPath") not in existing_paths
            and normalize_title(s.get("title", "")) not in existing_titles
        ]
        brain = cached_brain

    # Days since last publish
    days_since_last = None
    if enriched_published and enriched_published[0].get("date"):
        try:
            d0 = datetime.date.fromisoformat(enriched_published[0]["date"])
            days_since_last = max(0, (datetime.date.today() - d0).days)
        except ValueError:
            pass

    gem_cfg = cfg.get("geminiSettings") if isinstance(cfg.get("geminiSettings"), dict) else {}
    gemini_status = get_gemini_status(
        mode=str(gem_cfg.get("mode") or "auto"),
        model=str(gem_cfg.get("model") or GEMINI_DEFAULT_MODEL),
    )

    return {
        "t": int(now),
        "publicationUrl": pub_url,
        "vaultPath": VAULT,
        "stages": STAGES,
        "formats": FORMATS,
        "completedDestinations": COMPLETED_DESTINATIONS,
        "lensLabel": str(cfg.get("lensLabel") or "Editorial Lens").strip() or "Editorial Lens",
        "ndaaStages": _configured_lenses(cfg),
        "pillars": cfg.get("pillars", []),
        "sections": cfg.get("sections", []),
        "items": response_items,
        "autoReconciled": auto_reconciled,
        "gemini": gemini_status,
        "filterPresets": cfg.get("filterPresets", []),
        "substack": {
            "ok": live.get("ok", False),
            "cookieStatus": live.get("cookieStatus", "unconfigured"),
            "draftsStatus": live.get("draftsStatus", "unconfigured"),
            "liveDrafts": live.get("drafts", []),
            "totalPublished": live.get("totalPublished", len(enriched_published)),
            "daysSinceLast": days_since_last,
            "lastSync": live.get("t", 0),
        },
        "published": enriched_published,
        "analytics": {
            "pillars": pillar_counts,
            "sections": section_counts,
            "formats": format_counts,
            "ndaa": ndaa_counts,
            "recent30dPillars": recent_pillar_counts,
            "recent30dFormats": recent_format_counts,
        },
        "brain": brain,
    }


class StudioHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return  # Keep journald quiet

    def _allowed_hosts(self) -> set[str]:
        port = self.server.server_port if self.server else PORT
        return {f"127.0.0.1:{port}", f"localhost:{port}", "127.0.0.1", "localhost"}

    def _allowed_origins(self) -> set[str]:
        port = self.server.server_port if self.server else PORT
        return {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}

    def _send_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP_POLICY)

    def _check_host(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        if not host or host not in self._allowed_hosts():
            self._send_json({"error": "Invalid Host header"}, 403)
            return False
        return True

    def _check_post_security(self) -> bool:
        if not self._check_host():
            return False
        sec_fetch = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sec_fetch and sec_fetch not in ("same-origin", "none"):
            self._send_json({"error": "Cross-site POST blocked"}, 403)
            return False
        origin = (self.headers.get("Origin") or "").strip().lower().rstrip("/")
        if origin and origin not in self._allowed_origins():
            self._send_json({"error": "Cross-origin POST blocked"}, 403)
            return False
        referer = (self.headers.get("Referer") or "").strip()
        if referer:
            rp = urllib.parse.urlsplit(referer)
            ref_origin = f"{rp.scheme.lower()}://{rp.netloc.lower()}"
            if ref_origin not in self._allowed_origins():
                self._send_json({"error": "Cross-origin Referer blocked"}, 403)
                return False
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            self._send_json({"error": "Content-Type must be application/json"}, 415)
            return False
        return True

    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0 or length > 2_000_000:
            return {}
        raw = self.rfile.read(length)
        try:
            d = json.loads(raw.decode("utf-8"))
            return d if isinstance(d, dict) else {}
        except ValueError:
            return {}

    def do_GET(self) -> None:
        if not self._check_host():
            return
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/api/state":
            force = qs.get("force", ["0"])[0] == "1"
            self._send_json(_build_full_state(force_sync=force))
            return

        if path == "/api/note":
            raw_note_path = qs.get("path", [""])[0]
            real_note, err_msg, err_status = _validate_local_note_path(raw_note_path, require_note_ext=False)
            if err_msg or not real_note:
                self._send_json({"error": err_msg or "File not found"}, err_status)
                return
            try:
                with open(real_note, encoding="utf-8", errors="ignore") as f:
                    content = f.read(60000)
                self._send_json({"path": _to_portable_path(real_note), "content": content})
            except OSError as e:
                self._send_json({"error": str(e)}, 500)
            return

        # Serve static frontend files
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        if ".." in rel:
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        file_path = os.path.realpath(os.path.join(STATIC_DIR, rel))
        real_static = os.path.realpath(STATIC_DIR)
        if not file_path.startswith(real_static + os.sep) or not os.path.isfile(file_path):
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        ctype, _ = mimetypes.guess_type(file_path)
        with open(file_path, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:
        if not self._check_post_security():
            return
        path = urllib.parse.urlsplit(self.path).path
        body = self._read_json()

        if path == "/api/items":
            title = str(body.get("title") or "").strip()
            if not title:
                self._send_json({"error": "Title is required"}, 400)
                return
            create_md = bool(body.get("createVaultDraft", False))
            item_id = f"item_{int(time.time() * 1000)}"
            with _STATE_LOCK:
                cfg = _load_manager()
                fmt_val = body.get("format") if body.get("format") in FORMATS else "article"
                stage_val = body.get("stage") if body.get("stage") in STAGES else "idea"
                comp_date = str(body.get("completedDate") or "").strip()[:10]
                if stage_val == "completed" and not comp_date:
                    comp_date = datetime.date.today().isoformat()
                item: dict[str, Any] = {
                    "id": item_id,
                    "title": title[:160],
                    "subtitle": str(body.get("subtitle") or "").strip()[:240],
                    "stage": stage_val,
                    "format": fmt_val,
                    "pillar": str(body.get("pillar") or "").strip() or _default_pillar_name(cfg),
                    "section": str(body.get("section") or "").strip() or _default_section_name(cfg, fmt_val),
                    "ndaa": str(body.get("ndaa") or ""),
                    "targetDate": str(body.get("targetDate") or "").strip(),
                    "completedDate": comp_date,
                    "completedDestination": str(body.get("completedDestination") or "").strip()[:120],
                    "substackUrl": str(body.get("substackUrl") or "").strip(),
                    "vaultPath": _to_portable_path(str(body.get("vaultPath") or "").strip()),
                    "sourcePath": _to_portable_path(str(body.get("sourcePath") or "").strip()),
                    "notes": str(body.get("notes") or "").strip(),
                    "wordCount": 0,
                    "checklist": {},
                    "spinoffs": body.get("spinoffs") if isinstance(body.get("spinoffs"), dict) else {},
                    "createdAt": datetime.date.today().isoformat(),
                    "updatedAt": int(time.time()),
                }
                if stage_val == "completed":
                    item["ignoreAutoPublish"] = True
                if create_md and not item["vaultPath"]:
                    if item["stage"] == "idea":
                        item["stage"] = "outline"
                    item["vaultPath"] = _create_vault_draft(item, cfg=cfg)
                    item["queueGroup"] = _queue_group_for_rel(item["vaultPath"])
                    abs_new = _resolve_portable_path(item["vaultPath"])
                    if os.path.isfile(abs_new):
                        try:
                            with open(abs_new, encoding="utf-8", errors="ignore") as nf:
                                _, nb = parse_frontmatter(nf.read())
                            item["wordCount"] = len(nb.split())
                        except OSError:
                            pass
                elif item["vaultPath"]:
                    item["queueGroup"] = _queue_group_for_rel(item["vaultPath"])
                cfg["items"].insert(0, item)
                _save_manager(cfg)
            self._send_json({"ok": True, "item": item}, 201)
            return

        if path == "/api/items/update":
            item_id = str(body.get("id") or "")
            with _STATE_LOCK:
                cfg = _load_manager()
                found = next((x for x in cfg["items"] if x.get("id") == item_id), None)
                if not found:
                    self._send_json({"error": "Item not found"}, 404)
                    return
                prev_stage = str(found.get("stage") or "")
                for key in ("title", "subtitle", "stage", "format", "pillar", "section", "ndaa", "targetDate", "publishedDate", "completedDate", "completedDestination", "substackUrl", "notes", "checklist", "spinoffs"):
                    if key in body:
                        if key == "stage" and body[key] not in STAGES:
                            continue
                        if key == "completedDestination":
                            found[key] = str(body[key] or "").strip()[:120]
                        elif key == "completedDate":
                            found[key] = str(body[key] or "").strip()[:10]
                        else:
                            found[key] = body[key]
                new_stage = str(found.get("stage") or "")
                if prev_stage == "published" and new_stage != "published":
                    found["ignoreAutoPublish"] = True
                elif new_stage == "published":
                    found.pop("ignoreAutoPublish", None)
                    if not str(found.get("publishedDate") or "").strip():
                        found["publishedDate"] = datetime.date.today().isoformat()
                elif new_stage == "completed":
                    found["ignoreAutoPublish"] = True
                    if not str(found.get("completedDate") or "").strip():
                        found["completedDate"] = datetime.date.today().isoformat()
                found["updatedAt"] = int(time.time())
                if body.get("createVaultDraft") and not found.get("vaultPath"):
                    found["vaultPath"] = _create_vault_draft(found, cfg=cfg)
                    found["queueGroup"] = _queue_group_for_rel(found["vaultPath"])
                if found.get("vaultPath"):
                    _update_vault_frontmatter(found["vaultPath"], found)
                if found.get("sourcePath"):
                    _sync_upstream_source(
                        found["sourcePath"],
                        str(found.get("stage") or ""),
                        str(found.get("substackUrl") or ""),
                        str(found.get("publishedDate") or ""),
                    )
                _save_manager(cfg)
            self._send_json({"ok": True, "item": found})
            return

        if path == "/api/items/reconcile":
            targets = body.get("items")
            if not isinstance(targets, list):
                if body.get("id"):
                    targets = [{"id": body.get("id"), "url": body.get("url", ""), "date": body.get("date", "")}]
                else:
                    targets = []
            reconciled_ids: list[str] = []
            to_sync: list[tuple[str, str, dict[str, Any]]] = []
            with _STATE_LOCK:
                cfg = _load_manager()
                by_id = {x.get("id"): x for x in cfg.get("items", [])}
                for t in targets:
                    if not isinstance(t, dict):
                        continue
                    item_id = str(t.get("id") or "")
                    found = by_id.get(item_id)
                    if not found:
                        continue
                    found["stage"] = "published"
                    found.pop("ignoreAutoPublish", None)
                    url = str(t.get("url") or "").strip()
                    pdate = str(t.get("date") or "").strip()[:10]
                    if url:
                        found["substackUrl"] = url
                    found["publishedDate"] = pdate or found.get("publishedDate") or datetime.date.today().isoformat()
                    found["updatedAt"] = int(time.time())
                    reconciled_ids.append(item_id)
                    to_sync.append((found.get("vaultPath") or "", found.get("sourcePath") or "", dict(found)))
                if reconciled_ids:
                    _save_manager(cfg)
            for vp, sp, snap in to_sync:
                if vp:
                    _update_vault_frontmatter(vp, snap)
                if sp:
                    _sync_upstream_source(sp, "published", str(snap.get("substackUrl") or ""), str(snap.get("publishedDate") or ""))
            self._send_json({"ok": True, "reconciled": reconciled_ids})
            return

        if path == "/api/items/promote-active":
            item_id = str(body.get("id") or "")
            with _STATE_LOCK:
                cfg = _load_manager()
                found = next((x for x in cfg["items"] if x.get("id") == item_id), None)
                if not found:
                    self._send_json({"error": "Item not found"}, 404)
                    return
                moved = _promote_item_to_active(found)
                _save_manager(cfg)
            self._send_json({"ok": True, "moved": moved, "item": found})
            return

        if path == "/api/items/remove":
            # Removes from pipeline tracker ONLY; never deletes vault .md files (Zero-Deletion Rule!)
            item_id = str(body.get("id") or "")
            with _STATE_LOCK:
                cfg = _load_manager()
                cfg["items"] = [x for x in cfg["items"] if x.get("id") != item_id]
                _save_manager(cfg)
            self._send_json({"ok": True})
            return

        if path == "/api/items/archive":
            # Zero-Deletion retirement: sets status: archived, moves draft to 04_Archive/Retired_Substack_Drafts/,
            # logs the move in 00_Context/change-log.md, and removes the card from active tracking.
            item_id = str(body.get("id") or "")
            reason = str(body.get("reason") or "").strip()
            with _STATE_LOCK:
                cfg = _load_manager()
                found = next((x for x in cfg["items"] if x.get("id") == item_id), None)
                if not found:
                    self._send_json({"error": "Item not found"}, 404)
                    return
                snap = dict(found)
                moved, archived_path = _archive_item_files(snap, reason=reason)
                cfg["items"] = [x for x in cfg["items"] if x.get("id") != item_id]
                archived_list = cfg.setdefault("archivedItems", [])
                archived_list.insert(0, {
                    "id": snap.get("id") or "",
                    "title": snap.get("title") or "",
                    "originalVaultPath": snap.get("vaultPath") or "",
                    "archivedPath": archived_path,
                    "sourcePath": snap.get("sourcePath") or "",
                    "reason": reason,
                    "archivedAt": datetime.date.today().isoformat(),
                })
                _save_manager(cfg)
            _BRAIN_CACHE["t"] = 0.0
            self._send_json({"ok": True, "moved": moved, "archivedPath": archived_path})
            return

        if path == "/api/brain/dismiss":
            sid = str(body.get("id") or "")
            if sid:
                with _STATE_LOCK:
                    cfg = _load_manager()
                    ds = cfg.setdefault("dismissedSuggestions", [])
                    if sid not in ds:
                        ds.append(sid)
                    _save_manager(cfg)
            self._send_json({"ok": True})
            return

        if path == "/api/brain/reset-dismissed":
            with _STATE_LOCK:
                cfg = _load_manager()
                cfg["dismissedSuggestions"] = []
                _save_manager(cfg)
            _BRAIN_CACHE["t"] = 0.0
            self._send_json({"ok": True})
            return

        if path == "/api/published/tag":
            url = str(body.get("url") or "").strip()
            if not url:
                self._send_json({"error": "URL required"}, 400)
                return
            with _STATE_LOCK:
                cfg = _load_manager()
                meta = cfg.setdefault("publishedMeta", {}).setdefault(url, {})
                for key in ("pillar", "section", "ndaa", "format"):
                    if key in body:
                        meta[key] = str(body[key] or "")
                _save_manager(cfg)
            self._send_json({"ok": True})
            return

        if path == "/api/published/share":
            url = str(body.get("url") or "").strip()
            platform = str(body.get("platform") or "").strip()
            undo = bool(body.get("undo", False))
            if not url.startswith("https://") or platform not in ("linkedin", "x"):
                self._send_json({"error": "Invalid share request"}, 400)
                return
            with _STATE_LOCK:
                synd = _load_syndication()
                posts = synd.setdefault("posts", {})
                entry = posts.setdefault(url, {})
                if undo:
                    entry.pop(platform, None)
                    if not entry:
                        posts.pop(url, None)
                else:
                    entry[platform] = datetime.date.today().isoformat()
                _save_syndication(synd)
            self._send_json({"ok": True})
            return

        if path == "/api/taxonomy":
            with _STATE_LOCK:
                cfg = _load_manager()
                if isinstance(body.get("pillars"), list):
                    cfg["pillars"] = body["pillars"]
                if isinstance(body.get("sections"), list):
                    cfg["sections"] = body["sections"]
                _save_manager(cfg)
            self._send_json({"ok": True})
            return

        if path == "/api/gemini/config":
            mode = str(body.get("mode") or "").strip().lower()
            model = str(body.get("model") or "").strip()
            api_key = str(body.get("apiKey") or "").strip()
            clear_key = bool(body.get("clearKey", False))

            if clear_key:
                clear_gemini_api_key()
            elif api_key:
                ok_key, msg = save_gemini_api_key(api_key)
                if not ok_key:
                    self._send_json({"ok": False, "error": msg}, 400)
                    return

            with _STATE_LOCK:
                cfg = _load_manager()
                g = cfg.setdefault("geminiSettings", {"mode": "auto", "model": GEMINI_DEFAULT_MODEL})
                if mode in ("auto", "api", "agy", "cli"):
                    g["mode"] = mode
                if model:
                    g["model"] = model
                _save_manager(cfg)
                st = get_gemini_status(mode=str(g.get("mode") or "auto"), model=str(g.get("model") or GEMINI_DEFAULT_MODEL))
            self._send_json({"ok": True, "gemini": st})
            return

        if path == "/api/gemini/test":
            with _STATE_LOCK:
                cfg = _load_manager()
                g = cfg.get("geminiSettings") if isinstance(cfg.get("geminiSettings"), dict) else {}
            mode = str(body.get("mode") or g.get("mode") or "auto")
            model = str(body.get("model") or g.get("model") or GEMINI_DEFAULT_MODEL)
            res = test_gemini_connection(mode=mode, model=model)
            self._send_json(res, 200 if res.get("ok") else 400)
            return

        if path == "/api/gemini/filter":
            scope = str(body.get("scope") or "pipeline").strip().lower()
            query = str(body.get("query") or "").strip()
            if not query:
                self._send_json({"ok": False, "error": "Enter a search or filter prompt first."}, 400)
                return
            full_state = _build_full_state(force_sync=False)
            gem = full_state.get("gemini") or {}
            if scope == "brain":
                catalog = (full_state.get("brain") or {}).get("suggestions") or []
            elif scope == "published":
                catalog = full_state.get("published") or []
            else:
                scope = "pipeline"
                catalog = full_state.get("items") or []
            try:
                result = gemini_tailor_filters(
                    scope=scope,
                    query=query,
                    taxonomy={
                        "pillars": full_state.get("pillars") or [],
                        "sections": full_state.get("sections") or [],
                        "formats": full_state.get("formats") or FORMATS,
                        "ndaaStages": full_state.get("ndaaStages") or NDAA_STAGES,
                        "stages": full_state.get("stages") or STAGES,
                    },
                    items=catalog,
                    mode=str(gem.get("mode") or "auto"),
                    model=str(gem.get("model") or GEMINI_DEFAULT_MODEL),
                )
                self._send_json(result)
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, 400)
            return

        if path == "/api/presets/save":
            name = str(body.get("name") or "").strip()[:60]
            scope = str(body.get("scope") or "pipeline").strip().lower()
            if not name or scope not in ("pipeline", "brain", "published"):
                self._send_json({"ok": False, "error": "Preset name and valid scope are required."}, 400)
                return
            preset_id = str(body.get("id") or "").strip() or f"preset_{int(time.time() * 1000)}"
            filters = body.get("filters") if isinstance(body.get("filters"), dict) else {}
            preset = {
                "id": preset_id,
                "name": name,
                "scope": scope,
                "query": str(body.get("query") or "").strip()[:240],
                "summary": str(body.get("summary") or "").strip()[:220],
                "filters": filters,
                "createdAt": datetime.date.today().isoformat(),
            }
            with _STATE_LOCK:
                cfg = _load_manager()
                presets = cfg.setdefault("filterPresets", [])
                idx = next((i for i, p in enumerate(presets) if p.get("id") == preset_id), None)
                if idx is not None:
                    presets[idx] = preset
                else:
                    presets.insert(0, preset)
                _save_manager(cfg)
            self._send_json({"ok": True, "preset": preset})
            return

        if path == "/api/presets/delete":
            preset_id = str(body.get("id") or "").strip()
            with _STATE_LOCK:
                cfg = _load_manager()
                cfg["filterPresets"] = [p for p in cfg.get("filterPresets", []) if p.get("id") != preset_id]
                _save_manager(cfg)
            self._send_json({"ok": True})
            return

        if path == "/api/open":
            target = str(body.get("target") or "").strip()
            requested_app = str(body.get("app") or "").strip().lower()
            if not target:
                self._send_json({"error": "Empty target"}, 400)
                return
            is_web_url = False
            parsed_url = urllib.parse.urlsplit(target)
            if parsed_url.scheme in ("https", "http") and parsed_url.netloc:
                is_web_url = True
            real_local: str | None = None
            if not is_web_url:
                real_local, err_msg, err_status = _validate_local_note_path(target, require_note_ext=True)
                if err_msg or not real_local:
                    self._send_json({"error": err_msg or "Unsupported target"}, err_status)
                    return
            env = _graphical_env()
            cmd: list[str] | None = None
            if real_local:
                target = real_local
                ext = os.path.splitext(target)[1].lower()
                prefer_write = requested_app == "write" or ext in (".md", ".markdown", ".txt")
                if prefer_write:
                    write_bin = _resolve_write_app(env)
                    if write_bin:
                        cmd = [write_bin, target]
            if cmd is None:
                if sys.platform == "darwin":
                    opener = shutil.which("open", path=env.get("PATH"))
                    if opener:
                        cmd = [opener, target]
                else:
                    opener = shutil.which("xdg-open", path=env.get("PATH")) or shutil.which("gio", path=env.get("PATH"))
                    if opener:
                        cmd = [opener, "open", target] if os.path.basename(opener) == "gio" else [opener, target]
                if cmd is None:
                    self._send_json({"error": "No system URL opener found"}, 500)
                    return
            try:
                subprocess.Popen(
                    cmd,
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except OSError as e:
                self._send_json({"error": f"Failed to launch opener: {e}"}, 500)
                return
            self._send_json({"ok": True})
            return

        self._send_json({"error": "Unknown endpoint"}, 404)


_GRAPHICAL_ENV_KEYS = (
    "PATH",
    "WAYLAND_DISPLAY",
    "DISPLAY",
    "XDG_CURRENT_DESKTOP",
    "XDG_SESSION_TYPE",
    "XDG_RUNTIME_DIR",
    "XDG_DATA_DIRS",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "DBUS_SESSION_BUS_ADDRESS",
    "BROWSER",
    "QT_QPA_PLATFORM",
    "QT_QPA_PLATFORMTHEME",
    "QT_WAYLAND_DISABLE_WINDOWDECORATION",
    "MANGO_INSTANCE_SIGNATURE",
)


def _resolve_write_app(env: dict[str, str]) -> str | None:
    """Locate the Write app (omawrite) binary."""
    override = (env.get("BNLEEZ_PRESS_EDITOR") or env.get("SUBSTACK_STUDIO_EDITOR") or "").strip()
    if override:
        found = shutil.which(override, path=env.get("PATH")) or (
            override if os.path.isfile(override) and os.access(override, os.X_OK) else None
        )
        if found:
            return found
    for candidate in (
        shutil.which("omawrite", path=env.get("PATH")),
        os.path.expanduser("~/.local/bin/omawrite"),
    ):
        if candidate and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def _graphical_env() -> dict[str, str]:
    """Build an environment with active graphical display vars for xdg-open.

    bnleez-press.service may start at default.target before the Wayland
    compositor exports WAYLAND_DISPLAY / DISPLAY into systemd --user.
    """
    env = dict(os.environ)
    try:
        out = subprocess.check_output(
            ["systemctl", "--user", "show-environment"],
            text=True,
            timeout=2,
            stderr=subprocess.DEVNULL,
        )
        for line in out.splitlines():
            if "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k in _GRAPHICAL_ENV_KEYS and v:
                env[k] = v
    except (OSError, subprocess.SubprocessError):
        pass

    if not env.get("WAYLAND_DISPLAY"):
        runtime_dir = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        try:
            for name in sorted(os.listdir(runtime_dir)):
                if name.startswith("wayland-") and not name.endswith(".lock"):
                    env["WAYLAND_DISPLAY"] = name
                    env.setdefault("XDG_RUNTIME_DIR", runtime_dir)
                    break
        except OSError:
            pass
    return env


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), StudioHandler)
    print(f"bnleez Press listening on http://{HOST}:{PORT}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
