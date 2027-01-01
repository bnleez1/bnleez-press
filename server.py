#!/usr/bin/env python3
"""bnleez Press™ local server (127.0.0.1:47821).

Complete Idea -> Outline -> Drafting -> Ready -> Scheduled -> Published
local-first publication manager for Substack and X Articles backed by a Markdown knowledge vault.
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
X_DRAFTS_DIR = os.path.join(VAULT, "03_Outputs", "X")
X_QUEUE_DIR = os.path.join(X_DRAFTS_DIR, "Queue")
X_PUBLISHED_DIR = os.path.join(X_DRAFTS_DIR, "Published")
X_RETIRED_DIR = os.path.join(VAULT, "04_Archive", "Retired_X_Drafts")
PERMANENT_NOTES_DIR = os.path.join(VAULT, "05_Knowledge_Base", "Permanent Notes")
CHANGE_LOG_FILE = os.path.join(VAULT, "00_Context", "change-log.md")
PAGES_DIR = os.path.join(VAULT, "02_Creation", "Concepts_&_Themes", "Pages")

SKIP_SUBSTACK_DIRS = {"Published", "About", "Archive", ".git", ".obsidian", ".trash", ".stversions", ".stfolder"}
SKIP_X_DIRS = {"Published", "Archive", ".git", ".obsidian", ".trash", ".stversions", ".stfolder"}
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
LOCATIONS = ["substack", "x", "non-substack"]
FORMATS = ["article", "x-article", "note", "podcast", "video", "live"]
WORKFLOWS = ["write-first", "substack-first", "cross-post"]
NDAA_STAGES = ["Notice", "Decide", "Assess", "Adapt"]
COMPLETED_DESTINATIONS = [
    "Permanent Note",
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
    "xProfileUrl": (os.environ.get("BNLEEZ_PRESS_X_URL") or "").strip().rstrip("/"),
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
            "id": "preset_x_articles_queue",
            "name": "X Articles Queue",
            "scope": "pipeline",
            "query": "Unpublished X Articles in the pipeline",
            "summary": "Active and queued X Article drafts",
            "filters": {
                "search": "",
                "pillar": "",
                "section": "",
                "format": "",
                "location": "x",
                "workflow": "",
                "ndaa": "",
                "stage": "",
                "source": "",
                "queueGroup": "",
                "minWords": None,
                "maxWords": None,
                "scheduled": "",
                "published": "unpublished",
                "unsharedOn": "",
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
                "location": "",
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
_X_PUB_ARCHIVE_CACHE: dict[str, Any] = {"t": 0.0, "data": []}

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


def _scan_x_published_archive(force: bool = False) -> list[dict[str, Any]]:
    """Read published X Articles from 03_Outputs/X/Published/ for Published & Analytics."""
    now = time.time()
    if not force and _X_PUB_ARCHIVE_CACHE["data"] and (now - _X_PUB_ARCHIVE_CACHE["t"]) < 120:
        return _X_PUB_ARCHIVE_CACHE["data"]
    if not os.path.isdir(X_PUBLISHED_DIR):
        _X_PUB_ARCHIVE_CACHE["t"] = now
        _X_PUB_ARCHIVE_CACHE["data"] = []
        return []
    out: list[dict[str, Any]] = []
    try:
        entries = sorted(os.listdir(X_PUBLISHED_DIR))
    except OSError:
        return _X_PUB_ARCHIVE_CACHE["data"]
    for fn in entries:
        if not fn.endswith(".md") or fn.startswith("_") or fn == "README.md" or "(conflict " in fn:
            continue
        full = os.path.join(X_PUBLISHED_DIR, fn)
        if not os.path.isfile(full):
            continue
        try:
            st_mtime = os.path.getmtime(full)
            with open(full, encoding="utf-8", errors="ignore") as f:
                raw = f.read(16000)
        except OSError:
            continue
        fm, body = parse_frontmatter(raw)
        if str(fm.get("visibility") or "").strip().lower() == "restricted":
            continue
        heading = _extract_first_heading(body)
        title = str(fm.get("title") or "").strip() or heading or clean_filename_title(full)
        subtitle = str(fm.get("subtitle") or fm.get("summary") or "").strip() or extract_excerpt(body, 160)
        date_m = re.match(r"^(\d{4}-\d{2}-\d{2})[-_]", fn)
        pub_date = str(
            fm.get("published_date")
            or fm.get("x_published_date")
            or (date_m.group(1) if date_m else "")
            or fm.get("updated")
            or fm.get("created")
            or ""
        ).strip()[:10]
        ts = 0
        if re.match(r"^\d{4}-\d{2}-\d{2}$", pub_date):
            try:
                d = datetime.date.fromisoformat(pub_date)
                ts = int(datetime.datetime(d.year, d.month, d.day).timestamp())
            except ValueError:
                ts = int(st_mtime)
        else:
            pub_date = datetime.date.fromtimestamp(st_mtime).isoformat()
            ts = int(st_mtime)
        x_url = str(fm.get("x_url") or "").strip()
        tags = [str(t) for t in fm["tags"]] if isinstance(fm.get("tags"), list) else []
        out.append({
            "title": title,
            "heading": heading,
            "subtitle": subtitle,
            "date": pub_date,
            "ts": ts,
            "url": x_url,
            "pillar": str(fm.get("pillar") or "").strip(),
            "ndaa": str(fm.get("ndaa") or "").strip(),
            "workflow": str(fm.get("workflow") or "write-first").strip().lower(),
            "tags": tags,
            "format": "x-article",
            "channel": "x",
            "section": "X Articles",
            "source": "x-vault",
            "vaultPath": _to_portable_path(full),
            "wordCount": len(body.split()),
        })
    out.sort(key=lambda x: (x.get("ts", 0), x.get("date", "")), reverse=True)
    _X_PUB_ARCHIVE_CACHE["t"] = now
    _X_PUB_ARCHIVE_CACHE["data"] = out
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


def _normalize_location(
    raw: Any = None,
    vault_path: str = "",
    fm: dict[str, Any] | None = None,
    stage: str = "",
) -> str:
    s = str(raw or "").strip().lower()
    if s in ("substack", "x", "non-substack"):
        return s
    if s in ("x-article", "x-articles", "twitter", "x article", "x articles"):
        return "x"
    if s in ("permanent", "permanent-notes", "permanent notes", "off-substack", "non_substack", "non substack"):
        return "non-substack"
    rel = _to_portable_path(vault_path)
    if rel.startswith("05_Knowledge_Base/Permanent Notes/"):
        return "non-substack"
    if rel.startswith("03_Outputs/X/"):
        return "x"
    if isinstance(fm, dict):
        fm_loc = str(fm.get("location") or "").strip().lower()
        if fm_loc in ("substack", "x", "non-substack"):
            return fm_loc
        if fm_loc in ("x-article", "x-articles", "twitter"):
            return "x"
        if fm_loc in ("permanent", "permanent-notes", "off-substack", "non_substack", "non substack"):
            return "non-substack"
        fm_target = str(fm.get("target") or "").strip().lower()
        if fm_target == "x":
            return "x"
        if fm_target in ("non-substack", "permanent", "permanent-notes", "knowledge-base", "off-substack"):
            return "non-substack"
        fm_fmt = str(fm.get("format") or fm.get("content_type") or "").strip().lower()
        if fm_fmt == "x-article":
            return "x"
        fm_sub = str(fm.get("substack_status") or "").strip().lower()
        if fm_sub in ("not-for-substack", "skipped") and fm_target != "x":
            return "non-substack"
    return "substack"


def _queue_group_for_rel(rel_path: str) -> str:
    rel = _to_portable_path(rel_path)
    if rel.startswith("05_Knowledge_Base/Permanent Notes/"):
        return "Permanent Notes"
    if rel.startswith("03_Outputs/X/Published/"):
        return "X Published"
    x_prefix = "03_Outputs/X/"
    if rel.startswith(x_prefix):
        sub = rel[len(x_prefix):]
        if "/" not in sub:
            return "Active"
        return os.path.dirname(sub)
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
            "03_Outputs/Substack",
            "03_Outputs/Substack/Published",
            "03_Outputs/Substack/Queue/Standalone",
            "03_Outputs/X",
            "03_Outputs/X/Published",
        ):
            cand = os.path.join(VAULT, folder, f"{stem}.md")
            if os.path.isfile(cand):
                return f"{folder}/{stem}.md"
    return ""


def _sync_upstream_source(
    source_path: str,
    stage: str,
    substack_url: str = "",
    published_date: str = "",
    *,
    channel: str = "substack",
) -> None:
    """Back-sync substack_status or x_status (+ canonical URL/date on publish) to upstream source note."""
    if not source_path:
        return
    portable = _to_portable_path(source_path)
    if portable.startswith("drive:") or _is_blocked_rel(portable):
        return
    is_x = (channel or "substack").strip().lower() == "x"
    allowed_prefixes = ("02_Creation/", "05_Knowledge_Base/Permanent Notes/", "01_Inbox/")
    if is_x and portable.startswith("03_Outputs/Substack/") and not portable.startswith("03_Outputs/Substack/Published/"):
        allowed = True
    else:
        allowed = portable.startswith(allowed_prefixes)
    if not allowed:
        return
    abs_path = os.path.realpath(_resolve_portable_path(portable))
    if not abs_path.startswith(VAULT + os.sep) or not os.path.isfile(abs_path):
        return

    not_for_val = "not-for-x" if is_x else "not-for-substack"
    status_map = {
        "idea": "idea",
        "outline": "outline",
        "drafting": "draft",
        "ready": "ready",
        "scheduled": "scheduled",
        "published": "published",
        "completed": "skipped",
        "permanent": not_for_val,
        "not-for-substack": "not-for-substack",
        "not-for-x": "not-for-x",
        "archived": "archived",
    }
    ch_status = status_map.get((stage or "").lower())
    if not ch_status:
        return

    status_key = "x_status" if is_x else "substack_status"
    url_key = "x_url" if is_x else "substack_url"
    date_key = "x_published_date" if is_x else "substack_published_date"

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
            f"{status_key}: {ch_status}",
        ]
        if substack_url:
            new_lines.append(f'{url_key}: "{substack_url}"')
        if ch_status == "published":
            new_lines.append(f"{date_key}: {pub_date_val}")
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

    set_kv(status_key, ch_status)
    if substack_url:
        set_kv(url_key, substack_url)
    if ch_status == "published":
        if published_date or not any(re.match(rf"^{re.escape(date_key)}\s*:\s*\S+", ln) for ln in lines):
            set_kv(date_key, pub_date_val)
    set_kv("updated", datetime.date.today().isoformat())

    if lines != orig_lines:
        _atomic_write_text(abs_path, "---\n" + "\n".join(lines) + "\n---\n" + body)


def _update_vault_frontmatter(path: str, updates: dict[str, Any]) -> None:
    """Safely update YAML frontmatter keys in a vault draft (Substack, X) or permanent note while keeping body intact."""
    abs_path = _resolve_portable_path(path)
    if not abs_path or not os.path.isfile(abs_path):
        return
    # Safety guard: only write inside 03_Outputs/Substack/, 03_Outputs/X/, or 05_Knowledge_Base/Permanent Notes/
    real_drafts = os.path.realpath(SUBSTACK_DRAFTS_DIR)
    real_x = os.path.realpath(X_DRAFTS_DIR)
    real_perm = os.path.realpath(PERMANENT_NOTES_DIR)
    real_target = os.path.realpath(abs_path)
    in_drafts = real_target.startswith(real_drafts + os.sep)
    in_x = real_target.startswith(real_x + os.sep)
    in_perm = real_target.startswith(real_perm + os.sep)
    if not (in_drafts or in_x or in_perm):
        return
    try:
        with open(real_target, encoding="utf-8") as f:
            raw = f.read()
    except OSError:
        return

    loc_val = _normalize_location(updates.get("location"), path)
    is_non_substack = loc_val == "non-substack"
    is_x = loc_val == "x"

    m = re.match(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", raw, re.DOTALL)
    if not m:
        st_raw = str(updates.get("stage", "drafting"))
        mapped_st = "draft" if st_raw == "drafting" else st_raw
        title_clean = _clean_yaml_scalar(updates.get("title", "")).replace('"', "'")
        fm_lines = [
            f'title: "{title_clean}"',
            f'type: {"permanent" if is_non_substack else "output"}',
            f'location: {loc_val}',
            f'status: {mapped_st}',
            f'updated: {datetime.date.today().isoformat()}',
        ]
        if is_non_substack:
            fm_lines.append("substack_status: not-for-substack")
        elif is_x:
            fm_lines.insert(2, "target: x")
            fm_lines.insert(3, "format: x-article")
            fm_lines.append(f'x_status: {"skipped" if st_raw == "completed" else mapped_st}')
            if str(updates.get("xUrl") or "").strip():
                fm_lines.append(f'x_url: "{_clean_yaml_scalar(updates.get("xUrl")).replace(chr(34), chr(39))}"')
        else:
            fm_lines.insert(2, "target: substack")
            if st_raw == "completed":
                fm_lines.append("substack_status: skipped")
        if st_raw == "completed":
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
    if "location" in updates:
        set_kv("location", loc_val)
        if is_non_substack:
            set_kv("type", "permanent")
            set_kv("substack_status", "not-for-substack")
        elif is_x:
            set_kv("type", "output")
            set_kv("target", "x")
            set_kv("format", "x-article")
        else:
            set_kv("type", "output")
            set_kv("target", "substack")
    if "stage" in updates:
        st_val = str(updates["stage"])
        mapped_status = stage_map.get(st_val, "draft")
        set_kv("status", mapped_status)
        if is_non_substack:
            set_kv("substack_status", "not-for-substack")
        elif is_x:
            set_kv("x_status", "skipped" if st_val == "completed" else mapped_status)
        elif st_val == "completed":
            set_kv("substack_status", "skipped")
        elif any(re.match(r"^substack_status\s*:", ln) for ln in lines):
            set_kv("substack_status", mapped_status)
    if "pillar" in updates:
        set_kv("pillar", str(updates["pillar"]))
    if "section" in updates and not is_non_substack and not is_x:
        set_kv("newsletter_section", str(updates["section"]))
    if "format" in updates:
        set_kv("content_type", "x-article" if is_x else str(updates["format"]))
        if is_x:
            set_kv("format", "x-article")
    if "workflow" in updates and not is_non_substack:
        wf_val = str(updates["workflow"] or "").strip().lower()
        if wf_val in WORKFLOWS:
            set_kv("workflow", wf_val)
    if "ndaa" in updates:
        set_kv("ndaa", str(updates["ndaa"]))
    if "xUrl" in updates and is_x:
        set_kv("x_url", str(updates["xUrl"] or ""))
    if "substackUrl" in updates and not is_non_substack and not is_x:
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
    """Copy-and-compile a vault note inside 03_Outputs/Substack/, 03_Outputs/X/, or 05_Knowledge_Base/Permanent Notes/.

    - location == 'non-substack': writes directly to 05_Knowledge_Base/Permanent Notes/.
    - location == 'x': writes to 03_Outputs/X/Queue/ (idea/outline) or 03_Outputs/X/ (active),
      following 99_System/Templates/10_X_Article_Draft.md frontmatter and structure.
    - location == 'substack': writes to 03_Outputs/Substack/Queue/<Series|Standalone>/ or 03_Outputs/Substack/.
    """
    stage = str(item.get("stage") or "outline").lower()
    location = _normalize_location(item.get("location"))
    is_non_substack = location == "non-substack"
    is_x = location == "x"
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

    if is_non_substack:
        subdir = PERMANENT_NOTES_DIR
    elif is_x:
        subdir = X_QUEUE_DIR if stage in ("idea", "outline") else X_DRAFTS_DIR
    elif stage in ("idea", "outline") and src_portable:
        # Route queued/outlined items from source notes into Queue/ (using optional seriesRoutes tag mapping)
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
    default_stem = "X Article Draft" if is_x else "Substack Draft"
    base = _slugify_filename(item.get("title") or f"{default_stem} {datetime.date.today().isoformat()}")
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
    fmt = "x-article" if is_x else _clean_yaml_scalar(item.get("format") or "article")
    section = "X Articles" if is_x else _clean_yaml_scalar(item.get("section") or _default_section_name(cfg, fmt)).replace('"', '\\"')
    ndaa = _clean_yaml_scalar(item.get("ndaa") or "").replace('"', '\\"')
    audience = _clean_yaml_scalar(item.get("audience") or src_fm.get("audience") or "").replace('"', '\\"')
    target_date_val = _clean_yaml_scalar(item.get("targetDate") or "").replace('"', '\\"')
    substack_url_val = _clean_yaml_scalar(item.get("substackUrl") or "").replace('"', '\\"')
    x_url_val = _clean_yaml_scalar(item.get("xUrl") or "").replace('"', '\\"')
    workflow_val = str(item.get("workflow") or "").strip().lower()
    if workflow_val not in WORKFLOWS:
        workflow_val = "cross-post" if (is_x and src_portable.startswith("03_Outputs/Substack/")) else "write-first"
    src_note_name = _clean_yaml_scalar(os.path.splitext(os.path.basename(src_abs))[0] if src_abs else "")
    notes_text = str(item.get("notes") or "").strip()

    stage_status_map = {
        "idea": "idea",
        "outline": "outline",
        "drafting": "draft",
        "ready": "ready",
        "scheduled": "scheduled",
        "published": "published",
        "completed": "completed",
    }
    status_val = stage_status_map.get(stage, "outline")
    completed_date_val = _clean_yaml_scalar(item.get("completedDate") or "").replace('"', '\\"')
    completed_dest_val = _clean_yaml_scalar(item.get("completedDestination") or "").replace('"', '\\"')
    format_val = "x-article" if is_x else ("podcast" if fmt == "podcast" else "essay")
    tag_map = {
        "article": "substack-essay",
        "x-article": "x-article",
        "note": "substack-note",
        "podcast": "substack-podcast",
        "video": "substack-video",
        "live": "substack-live",
    }
    tags = [] if is_non_substack else [tag_map.get(fmt, "x-article" if is_x else "substack-essay")]
    skip_cross_tags = {"substack-essay", "substack-note", "substack-podcast", "substack-video", "substack-live"} if is_x else set()
    if isinstance(src_fm.get("tags"), list):
        for t in src_fm["tags"]:
            ts = str(t).strip()
            if ts and ts.lower() != "null" and ts.lower() not in skip_cross_tags and ts not in tags:
                tags.append(ts)
    if ndaa and f"lens-{ndaa.lower()}" not in {t.lower() for t in tags} and f"ndaa-{ndaa.lower()}" not in {t.lower() for t in tags}:
        tags.append(f"lens-{ndaa.lower()}")

    if is_non_substack:
        fmt = "note"
        lines = [
            "---",
            f'id: "{now_id}"',
            f'title: "{title}"',
            "type: permanent",
            "format: note",
            "content_type: note",
            f"status: {status_val}",
            "location: non-substack",
            "substack_status: not-for-substack",
            "visibility: public",
            f'created: "{today}"',
            f'updated: "{today}"',
            f'summary: "{summary}"',
            f'subtitle: "{subtitle}"',
            f'pillar: "{pillar}"',
            f'ndaa: "{ndaa}"',
            f'target_date: "{target_date_val}"',
        ]
        if audience:
            lines.append(f'audience: "{audience}"')
        if stage == "completed":
            if completed_date_val:
                lines.append(f'completed_date: "{completed_date_val}"')
            if completed_dest_val:
                lines.append(f'completed_destination: "{completed_dest_val}"')
    elif is_x:
        lines = [
            "---",
            f'id: "{now_id}"',
            f'title: "{title}"',
            "type: output",
            "format: x-article",
            "content_type: x-article",
            f"status: {status_val}",
            "location: x",
            "visibility: public",
            f'created: "{today}"',
            f'updated: "{today}"',
            f'summary: "{summary}"',
            "target: x",
            "destinations:",
            "  - x",
            f'x_status: {"skipped" if stage == "completed" else status_val}',
            f'x_url: "{x_url_val}"',
            f'subtitle: "{subtitle}"',
            f'pillar: "{pillar}"',
            f'ndaa: "{ndaa}"',
            f'target_date: "{target_date_val}"',
            f"workflow: {workflow_val}",
        ]
        if audience:
            lines.append(f'audience: "{audience}"')
        if stage == "completed":
            if completed_date_val:
                lines.append(f'completed_date: "{completed_date_val}"')
            if completed_dest_val:
                lines.append(f'completed_destination: "{completed_dest_val}"')
    else:
        lines = [
            "---",
            f'id: "{now_id}"',
            f'title: "{title}"',
            "type: output",
            f"format: {format_val}",
            f"content_type: {fmt}",
            f"status: {status_val}",
            "location: substack",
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
            f"workflow: {workflow_val}",
        ]
        if stage == "completed":
            lines.append("substack_status: skipped")
            if completed_date_val:
                lines.append(f'completed_date: "{completed_date_val}"')
            if completed_dest_val:
                lines.append(f'completed_destination: "{completed_dest_val}"')
        if audience:
            lines.insert(16, f'audience: "{audience}"')
    if src_note_name:
        lines.append("source_notes:")
        lines.append(f'  - "[[{src_note_name}]]"')
    else:
        lines.append("source_notes: []")
    if tags:
        lines.append("tags:")
        for t in tags[:8]:
            lines.append(f"  - {t}")
    else:
        lines.append("tags: []")
    lines.append("---")
    lines.append("")

    if src_body.strip():
        body_clean = src_body.lstrip("\n")
        lines.append(body_clean)
        if is_x and not re.search(r"^##\s+Companion\s+X\s+Promo\s+Post\b", body_clean, re.IGNORECASE | re.MULTILINE):
            lines.extend([
                "",
                "---",
                "",
                "## Companion X Promo Post (Optional)",
                "<!-- Feed teaser post to share when the X Article goes live (short hook + 2–3 takeaway bullets + link). -->",
                "",
                "> [Draft 1–3 line feed hook here]",
                "",
            ])
    else:
        lines.append(f"# {item.get('title') or 'Untitled'}")
        lines.append("")
        if notes_text:
            lines.append(notes_text)
            lines.append("")
        if is_non_substack:
            lines.extend([
                "## Core Idea",
                "",
                "## Notes & Connections",
                "",
            ])
        elif is_x:
            lines.extend([
                "<!-- 1: Single-sentence hook (~10–14 words: sharp claim, moment, or surprising insight). -->",
                "",
                "<!-- 3: Three crisp sentences establishing context, stakes, and who this matters for. -->",
                "",
                "<!-- 1: One punchy thesis sentence stating what the reader will walk away with. -->",
                "",
                "## Subhead 1 — First Main Takeaway",
                "",
                "## Subhead 2 — Second Main Takeaway",
                "",
                "## Subhead 3 — Third Main Takeaway",
                "",
                "## Final Takeaway / Call to Conversation",
                "",
                "---",
                "",
                "## Companion X Promo Post (Optional)",
                "<!-- Feed teaser post to share when the X Article goes live (short hook + 2–3 takeaway bullets + link). -->",
                "",
                "> [Draft 1–3 line feed hook here]",
                "",
            ])
        elif fmt == "podcast":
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
        if is_x:
            _sync_upstream_source(src_portable, stage, x_url_val, channel="x")
        else:
            _sync_upstream_source(src_portable, "permanent" if is_non_substack else stage, channel="substack")
    return _to_portable_path(dest)


def _promote_item_to_active(item: dict[str, Any]) -> bool:
    """Move a queued draft from 03_Outputs/Substack/Queue/... or 03_Outputs/X/Queue/... up to Active Desk."""
    rel = _to_portable_path(item.get("vaultPath") or "")
    if rel.startswith("03_Outputs/X/Queue/"):
        queue_dir, active_dir, channel = X_QUEUE_DIR, X_DRAFTS_DIR, "x"
    elif rel.startswith("03_Outputs/Substack/Queue/"):
        queue_dir, active_dir, channel = SUBSTACK_QUEUE_DIR, SUBSTACK_DRAFTS_DIR, "substack"
    else:
        return False

    src_abs = os.path.realpath(_resolve_portable_path(rel))
    real_queue = os.path.realpath(queue_dir)
    if not src_abs.startswith(real_queue + os.sep) or not os.path.isfile(src_abs):
        return False

    base_name = os.path.basename(src_abs)
    stem, ext = os.path.splitext(base_name)
    dest = os.path.join(active_dir, base_name)
    counter = 2
    while os.path.exists(dest):
        dest = os.path.join(active_dir, f"{stem} ({counter}){ext}")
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
        url_val = item.get("xUrl") if channel == "x" else item.get("substackUrl")
        _sync_upstream_source(item["sourcePath"], item["stage"], str(url_val or ""), channel=channel)
    return True


def _publish_x_item(item: dict[str, Any], x_url: str = "", published_date: str = "") -> tuple[bool, str]:
    """Mark an X Article item Published, sync YAML frontmatter, and move file to 03_Outputs/X/Published/."""
    clean_url = str(x_url or item.get("xUrl") or "").strip()
    pub_date = str(published_date or item.get("publishedDate") or "").strip()[:10] or datetime.date.today().isoformat()

    item["stage"] = "published"
    item["location"] = "x"
    item["format"] = "x-article"
    if clean_url:
        item["xUrl"] = clean_url
    item["publishedDate"] = pub_date
    item["updatedAt"] = int(time.time())

    rel = _to_portable_path(item.get("vaultPath") or "")
    moved = False
    dest_rel = rel

    if rel and rel.startswith("03_Outputs/X/"):
        _update_vault_frontmatter(rel, item)
        if not rel.startswith("03_Outputs/X/Published/"):
            src_abs = os.path.realpath(_resolve_portable_path(rel))
            real_x = os.path.realpath(X_DRAFTS_DIR)
            real_x_pub = os.path.realpath(X_PUBLISHED_DIR)
            if (
                src_abs.startswith(real_x + os.sep)
                and not src_abs.startswith(real_x_pub + os.sep)
                and os.path.isfile(src_abs)
            ):
                os.makedirs(X_PUBLISHED_DIR, exist_ok=True)
                base_name = os.path.basename(src_abs)
                stem, ext = os.path.splitext(base_name)
                dest = os.path.join(X_PUBLISHED_DIR, base_name)
                counter = 2
                while os.path.exists(dest):
                    dest = os.path.join(X_PUBLISHED_DIR, f"{stem} ({counter}){ext}")
                    counter += 1
                shutil.move(src_abs, dest)
                dest_rel = _to_portable_path(dest)
                item["vaultPath"] = dest_rel
                item["queueGroup"] = "X Published"
                if str(item.get("id") or "").startswith("vault_"):
                    item["id"] = f"vault_{hashlib.sha1(dest_rel.encode('utf-8')).hexdigest()[:10]}"
                moved = True
                rationale = f'Published X Article "{item.get("title") or stem}" via bnleez Press'
                _append_change_log(rel, dest_rel, rationale, heading="bnleez Press X Article Published")

    if item.get("sourcePath"):
        _sync_upstream_source(item["sourcePath"], "published", clean_url, pub_date, channel="x")

    _X_PUB_ARCHIVE_CACHE["t"] = 0.0
    _BRAIN_CACHE["t"] = 0.0
    return moved, dest_rel


def _append_change_log(orig_rel: str, dest_rel: str, rationale: str, heading: str = "bnleez Press Archive") -> None:
    """Append a non-destructive move entry to 00_Context/change-log.md."""
    if not os.path.isfile(CHANGE_LOG_FILE):
        return
    today = datetime.date.today().isoformat()
    safe_reason = rationale.replace("|", "/").strip() or "Retired Substack draft via bnleez Press"
    block = (
        f"\n### {heading} ({today})\n\n"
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


def _prepare_permanent_note_frontmatter(path: str, item: dict[str, Any], preserve_stage: bool = False) -> None:
    """Convert a Substack or X draft's YAML frontmatter into a clean permanent note."""
    abs_path = _resolve_portable_path(path)
    if not abs_path or not os.path.isfile(abs_path):
        return
    real_drafts = os.path.realpath(SUBSTACK_DRAFTS_DIR)
    real_pub = os.path.realpath(SUBSTACK_PUBLISHED_DIR)
    real_x = os.path.realpath(X_DRAFTS_DIR)
    real_x_pub = os.path.realpath(X_PUBLISHED_DIR)
    real_target = os.path.realpath(abs_path)
    in_sub = real_target.startswith(real_drafts + os.sep) and not real_target.startswith(real_pub + os.sep)
    in_x = real_target.startswith(real_x + os.sep) and not real_target.startswith(real_x_pub + os.sep)
    if not (in_sub or in_x):
        return
    try:
        with open(real_target, encoding="utf-8") as f:
            raw = f.read()
    except OSError:
        return

    today = datetime.date.today().isoformat()
    stage_status_map = {
        "idea": "idea",
        "outline": "outline",
        "drafting": "draft",
        "ready": "ready",
        "scheduled": "scheduled",
        "completed": "completed",
    }
    target_status = stage_status_map.get(str(item.get("stage") or "").lower(), "active") if preserve_stage else "active"
    m = re.match(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", raw, re.DOTALL)
    if not m:
        title_clean = _clean_yaml_scalar(item.get("title") or os.path.splitext(os.path.basename(real_target))[0]).replace('"', "'")
        fm_lines = [
            f'title: "{title_clean}"',
            "type: permanent",
            f"status: {target_status}",
            "location: non-substack",
            "substack_status: not-for-substack",
            f'updated: "{today}"',
        ]
        if in_x:
            fm_lines.append("x_status: not-for-x")
        _atomic_write_text(real_target, "---\n" + "\n".join(fm_lines) + "\n---\n\n" + raw)
        return

    fm_lines_in = m.group(1).splitlines()
    body = raw[m.end():]

    strip_always = {"newsletter_section"}
    if not preserve_stage:
        strip_always |= {
            "content_type",
            "target_date",
            "completed_date",
            "completed_destination",
        }
    strip_if_empty = {"substack_url", "substack_draft_url", "x_url"}
    auto_channel_tags = {
        "substack-essay",
        "substack-note",
        "substack-podcast",
        "substack-video",
        "substack-live",
        "x-article",
    }

    lines: list[str] = []
    i = 0
    while i < len(fm_lines_in):
        ln = fm_lines_in[i]
        km = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", ln)
        if km:
            key = km.group(1)
            val_raw = km.group(2).strip()
            val_unquoted = val_raw.strip('"').strip("'").strip().lower()

            if key in strip_always:
                i += 1
                continue
            if key == "target" and val_unquoted in ("substack", "x"):
                i += 1
                continue
            if key == "workflow" and val_unquoted in ("write-first", "cross-post"):
                i += 1
                continue
            if key in strip_if_empty and not val_unquoted:
                i += 1
                continue
            if key == "tags":
                if val_raw.startswith("[") and val_raw.endswith("]"):
                    inner = [t.strip() for t in val_raw[1:-1].split(",") if t.strip()]
                    kept = [t for t in inner if t.strip('"').strip("'").strip().lower() not in auto_channel_tags]
                    lines.append(f"tags: [{', '.join(kept)}]" if kept else "tags: []")
                    i += 1
                    continue
                if not val_raw:
                    tag_items: list[str] = []
                    j = i + 1
                    while j < len(fm_lines_in) and re.match(r"^\s+-\s+", fm_lines_in[j]):
                        item_val = re.sub(r"^\s+-\s+", "", fm_lines_in[j]).strip().strip('"').strip("'").strip().lower()
                        if item_val not in auto_channel_tags:
                            tag_items.append(fm_lines_in[j])
                        j += 1
                    if tag_items:
                        lines.append("tags:")
                        lines.extend(tag_items)
                    else:
                        lines.append("tags: []")
                    i = j
                    continue
        lines.append(ln)
        i += 1

    def set_kv(key: str, val: str) -> None:
        clean = _clean_yaml_scalar(val)
        quoted = clean
        if any(c in clean for c in (":", "#", '"', "'")) or clean == "":
            escaped = clean.replace('"', '\\"')
            quoted = f'"{escaped}"'
        pattern = re.compile(rf"^{re.escape(key)}\s*:")
        for idx, existing_ln in enumerate(lines):
            if pattern.match(existing_ln):
                lines[idx] = f"{key}: {quoted}"
                return
        lines.append(f"{key}: {quoted}")

    set_kv("type", "permanent")
    set_kv("format", "note")
    if preserve_stage:
        set_kv("content_type", "note")
    set_kv("status", target_status)
    set_kv("location", "non-substack")
    set_kv("substack_status", "not-for-substack")
    if in_x:
        set_kv("x_status", "not-for-x")
    set_kv("updated", today)
    _atomic_write_text(real_target, "---\n" + "\n".join(lines) + "\n---\n" + body)


def _relocate_item_for_location(
    item: dict[str, Any],
    new_location: str,
    cfg: dict[str, Any] | None = None,
    reason: str = "",
) -> tuple[bool, str]:
    """Automatically sync a tracked item's .md file across 03_Outputs/Substack/, 03_Outputs/X/, and Permanent Notes."""
    loc = _normalize_location(new_location)
    rel = _to_portable_path(item.get("vaultPath") or "")
    if not rel:
        return False, ""

    real_drafts = os.path.realpath(SUBSTACK_DRAFTS_DIR)
    real_pub = os.path.realpath(SUBSTACK_PUBLISHED_DIR)
    real_x = os.path.realpath(X_DRAFTS_DIR)
    real_x_pub = os.path.realpath(X_PUBLISHED_DIR)
    real_perm = os.path.realpath(PERMANENT_NOTES_DIR)
    src_abs = os.path.realpath(_resolve_portable_path(rel))
    if not os.path.isfile(src_abs):
        return False, ""

    # Never relocate canonical published archives
    if (
        rel.startswith("03_Outputs/Substack/Published/")
        or rel.startswith("03_Outputs/X/Published/")
        or src_abs.startswith(real_pub + os.sep)
        or src_abs.startswith(real_x_pub + os.sep)
    ):
        return False, ""

    in_sub = src_abs.startswith(real_drafts + os.sep)
    in_x = src_abs.startswith(real_x + os.sep)
    in_perm = src_abs.startswith(real_perm + os.sep)
    if not (in_sub or in_x or in_perm):
        return False, ""

    stage = str(item.get("stage") or "outline").lower()

    if loc == "non-substack":
        if in_perm:
            return False, ""
        _prepare_permanent_note_frontmatter(rel, item, preserve_stage=True)
        target_dir = PERMANENT_NOTES_DIR
        loc_desc = "Permanent Notes"
    elif loc == "x":
        if in_x:
            return False, ""
        target_dir = X_QUEUE_DIR if stage in ("idea", "outline") else X_DRAFTS_DIR
        loc_desc = "X Articles"
    else:
        if in_sub:
            return False, ""
        target_dir = os.path.join(SUBSTACK_QUEUE_DIR, "Standalone") if stage in ("idea", "outline") else SUBSTACK_DRAFTS_DIR
        loc_desc = "Substack"

    os.makedirs(target_dir, exist_ok=True)
    base_name = os.path.basename(src_abs)
    stem, ext = os.path.splitext(base_name)
    dest = os.path.join(target_dir, base_name)
    counter = 2
    while os.path.exists(dest):
        dest = os.path.join(target_dir, f"{stem} ({counter}){ext}")
        counter += 1
    shutil.move(src_abs, dest)
    dest_rel = _to_portable_path(dest)
    item["vaultPath"] = dest_rel
    item["queueGroup"] = _queue_group_for_rel(dest_rel)
    if str(item.get("id") or "").startswith("vault_"):
        item["id"] = f"vault_{hashlib.sha1(dest_rel.encode('utf-8')).hexdigest()[:10]}"
    rationale = reason.strip() or f'Switched "{item.get("title") or stem}" location to {loc_desc} via bnleez Press'
    _append_change_log(rel, dest_rel, rationale, heading="bnleez Press Location Change")
    return True, dest_rel


def _move_item_to_permanent_notes(item: dict[str, Any], reason: str = "") -> tuple[bool, str]:
    """Non-destructively move a Substack or X draft into 05_Knowledge_Base/Permanent Notes/."""
    rel = _to_portable_path(item.get("vaultPath") or "")
    is_sub = rel.startswith("03_Outputs/Substack/") and not rel.startswith("03_Outputs/Substack/Published/")
    is_x = rel.startswith("03_Outputs/X/") and not rel.startswith("03_Outputs/X/Published/")
    if not (is_sub or is_x):
        return False, ""
    src_abs = os.path.realpath(_resolve_portable_path(rel))
    real_drafts = os.path.realpath(SUBSTACK_DRAFTS_DIR)
    real_pub = os.path.realpath(SUBSTACK_PUBLISHED_DIR)
    real_x = os.path.realpath(X_DRAFTS_DIR)
    real_x_pub = os.path.realpath(X_PUBLISHED_DIR)
    valid_sub = src_abs.startswith(real_drafts + os.sep) and not src_abs.startswith(real_pub + os.sep)
    valid_x = src_abs.startswith(real_x + os.sep) and not src_abs.startswith(real_x_pub + os.sep)
    if not (valid_sub or valid_x) or not os.path.isfile(src_abs):
        return False, ""

    _prepare_permanent_note_frontmatter(rel, item)

    os.makedirs(PERMANENT_NOTES_DIR, exist_ok=True)
    base_name = os.path.basename(src_abs)
    stem, ext = os.path.splitext(base_name)
    dest = os.path.join(PERMANENT_NOTES_DIR, base_name)
    counter = 2
    while os.path.exists(dest):
        dest = os.path.join(PERMANENT_NOTES_DIR, f"{stem} ({counter}){ext}")
        counter += 1

    shutil.move(src_abs, dest)
    dest_rel = _to_portable_path(dest)
    rationale = reason.strip() or f'Moved keeper "{item.get("title") or stem}" to Permanent Notes via bnleez Press'
    _append_change_log(rel, dest_rel, rationale, heading="bnleez Press Permanent Note")
    if item.get("sourcePath"):
        _sync_upstream_source(item["sourcePath"], "permanent", "", channel="x" if is_x else "substack")
    return True, dest_rel


def _archive_item_files(item: dict[str, Any], reason: str = "") -> tuple[bool, str]:
    """Non-destructively retire a Substack or X vault draft: mark status: archived, move to 04_Archive/, log move."""
    rel = _to_portable_path(item.get("vaultPath") or "")
    is_sub = rel.startswith("03_Outputs/Substack/") and not rel.startswith("03_Outputs/Substack/Published/")
    is_x = rel.startswith("03_Outputs/X/") and not rel.startswith("03_Outputs/X/Published/")
    if not (is_sub or is_x):
        return False, ""
    src_abs = os.path.realpath(_resolve_portable_path(rel))
    if is_x:
        real_root, real_pub, retired_dir, channel, label = (
            os.path.realpath(X_DRAFTS_DIR),
            os.path.realpath(X_PUBLISHED_DIR),
            X_RETIRED_DIR,
            "x",
            "X Article draft",
        )
    else:
        real_root, real_pub, retired_dir, channel, label = (
            os.path.realpath(SUBSTACK_DRAFTS_DIR),
            os.path.realpath(SUBSTACK_PUBLISHED_DIR),
            SUBSTACK_RETIRED_DIR,
            "substack",
            "Substack draft",
        )
    if (
        not src_abs.startswith(real_root + os.sep)
        or src_abs.startswith(real_pub + os.sep)
        or not os.path.isfile(src_abs)
    ):
        return False, ""

    # Mark frontmatter status: archived before moving
    _update_vault_frontmatter(rel, {"stage": "archived", "location": channel})

    os.makedirs(retired_dir, exist_ok=True)
    base_name = os.path.basename(src_abs)
    stem, ext = os.path.splitext(base_name)
    dest = os.path.join(retired_dir, base_name)
    counter = 2
    while os.path.exists(dest):
        dest = os.path.join(retired_dir, f"{stem} ({counter}){ext}")
        counter += 1

    shutil.move(src_abs, dest)
    dest_rel = _to_portable_path(dest)
    rationale = reason.strip() or f'Retired {label} "{item.get("title") or stem}" via bnleez Press'
    _append_change_log(rel, dest_rel, rationale)
    if item.get("sourcePath"):
        _sync_upstream_source(item["sourcePath"], "archived", "", channel=channel)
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
        norm_loc = _normalize_location(it.get("location"), new_vp, stage=str(it.get("stage") or ""))
        if it.get("location") != norm_loc:
            it["location"] = norm_loc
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
                    for k in ("title", "subtitle", "stage", "location", "workflow", "format", "pillar", "section", "ndaa", "targetDate", "publishedDate", "completedDate", "completedDestination", "substackUrl", "xUrl", "notes", "wordCount", "updatedAt"):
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
    """Recursively sync every draft .md in 03_Outputs/Substack/ and 03_Outputs/X/ (incl. Queue/, excl. Published/About)."""
    changed = False

    # Reconcile tracked Studio cards whose draft file was manually moved into 05_Knowledge_Base/Permanent Notes/
    # or 03_Outputs/X/Published/, and refresh metadata for already-tracked Non-Substack / X Published cards.
    for it in cfg.get("items") or []:
        vp = _to_portable_path(it.get("vaultPath") or "")
        if (
            (vp.startswith("03_Outputs/Substack/") and not vp.startswith("03_Outputs/Substack/Published/"))
            or (vp.startswith("03_Outputs/X/") and not vp.startswith("03_Outputs/X/Published/"))
        ) and it.get("stage") != "published":
            src_abs = _resolve_portable_path(vp)
            if src_abs and not os.path.exists(src_abs):
                if os.path.isdir(PERMANENT_NOTES_DIR):
                    perm_candidate = os.path.join(PERMANENT_NOTES_DIR, os.path.basename(vp))
                    if os.path.isfile(perm_candidate):
                        it["vaultPath"] = _to_portable_path(perm_candidate)
                        it["location"] = "non-substack"
                        it["format"] = "note"
                        it["queueGroup"] = "Permanent Notes"
                        it["ignoreAutoPublish"] = True
                        changed = True
                        vp = it["vaultPath"]
                if vp.startswith("03_Outputs/X/") and os.path.isdir(X_PUBLISHED_DIR):
                    xpub_candidate = os.path.join(X_PUBLISHED_DIR, os.path.basename(vp))
                    if os.path.isfile(xpub_candidate):
                        it["vaultPath"] = _to_portable_path(xpub_candidate)
                        it["location"] = "x"
                        it["format"] = "x-article"
                        it["stage"] = "published"
                        it["queueGroup"] = "X Published"
                        try:
                            with open(xpub_candidate, encoding="utf-8", errors="ignore") as xf:
                                fm_x, body_x = parse_frontmatter(xf.read(24000))
                            if str(fm_x.get("x_url") or "").strip():
                                it["xUrl"] = str(fm_x["x_url"]).strip()
                            xp_date = str(fm_x.get("published_date") or fm_x.get("x_published_date") or "").strip()[:10]
                            if xp_date:
                                it["publishedDate"] = xp_date
                            it["wordCount"] = len(body_x.split())
                        except OSError:
                            pass
                        changed = True
                        vp = it["vaultPath"]
        if vp.startswith("05_Knowledge_Base/Permanent Notes/"):
            perm_abs = _resolve_portable_path(vp)
            if perm_abs and os.path.isfile(perm_abs):
                try:
                    with open(perm_abs, encoding="utf-8", errors="ignore") as pf:
                        raw_p = pf.read(24000)
                    fm_p, body_p = parse_frontmatter(raw_p)
                    wc_p = len(body_p.split())
                    dh_p = _extract_first_heading(body_p)
                    if it.get("wordCount") != wc_p:
                        it["wordCount"] = wc_p
                        changed = True
                    if dh_p and it.get("docHeading") != dh_p:
                        it["docHeading"] = dh_p
                        changed = True
                    if it.get("location") != "non-substack":
                        it["location"] = "non-substack"
                        changed = True
                    if it.get("queueGroup") != "Permanent Notes":
                        it["queueGroup"] = "Permanent Notes"
                        changed = True
                except OSError:
                    pass
        elif vp.startswith("03_Outputs/X/Published/"):
            xpub_abs = _resolve_portable_path(vp)
            if xpub_abs and os.path.isfile(xpub_abs):
                try:
                    with open(xpub_abs, encoding="utf-8", errors="ignore") as xf:
                        raw_x = xf.read(24000)
                    fm_x, body_x = parse_frontmatter(raw_x)
                    wc_x = len(body_x.split())
                    if it.get("wordCount") != wc_x:
                        it["wordCount"] = wc_x
                        changed = True
                    xu = str(fm_x.get("x_url") or "").strip()
                    if xu and it.get("xUrl") != xu:
                        it["xUrl"] = xu
                        changed = True
                    if it.get("queueGroup") != "X Published":
                        it["queueGroup"] = "X Published"
                        changed = True
                except OSError:
                    pass

    by_path = {_to_portable_path(it.get("vaultPath") or ""): it for it in cfg["items"] if it.get("vaultPath")}

    walk_roots = [
        (SUBSTACK_DRAFTS_DIR, SKIP_SUBSTACK_DIRS, "substack"),
        (X_DRAFTS_DIR, SKIP_X_DIRS, "x"),
    ]
    for root_dir, skip_dirs, default_channel in walk_roots:
        if not os.path.isdir(root_dir):
            continue
        for dirpath, dirnames, filenames in os.walk(root_dir):
            dirnames[:] = sorted(
                d for d in dirnames
                if not d.startswith(".") and d not in skip_dirs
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
                default_status = "outline" if queue_group != "Active" else "draft"
                stage_src = str(fm.get("status") or (fm.get("x_status") if default_channel == "x" else "") or default_status)
                stage = _status_to_stage(stage_src)
                loc_val = _normalize_location(fm.get("location") or default_channel, rel, fm=fm, stage=stage)
                is_x = loc_val == "x"
                if is_x:
                    fmt = "x-article"
                else:
                    fmt = str(fm.get("content_type") or "").strip().lower()
                    if fmt not in FORMATS:
                        fmt = infer_format("Substack Drafts", len(body.split()), blob, tags)
                pillar = str(fm.get("pillar") or "").strip() or infer_pillar(blob, tags, pillars=cfg.get("pillars"))
                section = "X Articles" if is_x else (str(fm.get("newsletter_section") or "").strip() or infer_section(pillar, fmt, sections=cfg.get("sections")))
                ndaa = str(fm.get("ndaa") or "").strip() or infer_ndaa(blob, tags, lenses=_configured_lenses(cfg))
                draft_url = str(fm.get("substack_draft_url") or fm.get("substack_url") or "").strip()
                x_url = str(fm.get("x_url") or "").strip()
                workflow_val = str(fm.get("workflow") or "").strip().lower()
                if workflow_val not in WORKFLOWS:
                    workflow_val = "write-first"
                target_date = str(fm.get("target_date") or "").strip()
                pub_date = str(fm.get("published_date") or (fm.get("x_published_date") if is_x else fm.get("substack_published_date")) or "").strip()[:10]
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
                        "location": loc_val,
                        "workflow": workflow_val,
                        "format": fmt,
                        "pillar": pillar,
                        "section": section,
                        "ndaa": ndaa,
                        "targetDate": target_date,
                        "publishedDate": pub_date,
                        "completedDate": comp_date,
                        "completedDestination": comp_dest,
                        "substackUrl": "" if is_x else draft_url,
                        "xUrl": x_url if is_x else "",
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
                    if not is_x and draft_url and not existing.get("substackUrl"):
                        existing["substackUrl"] = draft_url
                        changed = True
                    if is_x and x_url and not existing.get("xUrl"):
                        existing["xUrl"] = x_url
                        changed = True
                    if workflow_val and not existing.get("workflow"):
                        existing["workflow"] = workflow_val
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

    # Enrich published posts (Substack live + X Articles vault archive) with pillar, section, ndaa, and syndication share marks
    pub_meta = cfg.get("publishedMeta") or {}
    synd_posts = synd.get("posts") or {}
    enriched_published: list[dict[str, Any]] = []
    substack_match_live: list[dict[str, Any]] = []
    pillar_counts: dict[str, int] = {}
    section_counts: dict[str, int] = {}
    format_counts: dict[str, int] = {}
    ndaa_counts: dict[str, int] = {}
    channel_counts: dict[str, int] = {"substack": 0, "x": 0}
    recent_pillar_counts: dict[str, int] = {}
    recent_format_counts: dict[str, int] = {}
    recent_channel_counts: dict[str, int] = {"substack": 0, "x": 0}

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
            "channel": "substack",
            "format": meta.get("format") or kind,
            "pillar": pillar,
            "section": section,
            "ndaa": ndaa,
            "url": url,
            "pubKey": url,
            "shares": shares,
            "taggedManually": bool(meta),
        }
        enriched_published.append(enriched)
        substack_match_live.append(enriched)

        pillar_counts[pillar] = pillar_counts.get(pillar, 0) + 1
        section_counts[section] = section_counts.get(section, 0) + 1
        format_counts[enriched["format"]] = format_counts.get(enriched["format"], 0) + 1
        channel_counts["substack"] = channel_counts.get("substack", 0) + 1
        if ndaa:
            ndaa_counts[ndaa] = ndaa_counts.get(ndaa, 0) + 1
        if enriched["ts"] >= cutoff_30d:
            recent_pillar_counts[pillar] = recent_pillar_counts.get(pillar, 0) + 1
            recent_format_counts[enriched["format"]] = recent_format_counts.get(enriched["format"], 0) + 1
            recent_channel_counts["substack"] = recent_channel_counts.get("substack", 0) + 1

    # Merge published X Articles from 03_Outputs/X/Published/
    x_pub_archive = _scan_x_published_archive(force=force_sync)
    for xp in x_pub_archive:
        x_url = xp.get("url") or ""
        vp_key = xp.get("vaultPath") or ""
        pub_key = x_url or vp_key
        meta = pub_meta.get(pub_key) or (pub_meta.get(vp_key) if vp_key else None) or {}
        title = xp.get("title") or "Untitled"
        subtitle = xp.get("subtitle") or ""
        blob = (title + " " + subtitle).lower()
        tags = xp.get("tags") or []

        pillar = meta.get("pillar") or xp.get("pillar") or infer_pillar(blob, tags, pillars=cfg.get("pillars"))
        ndaa = meta.get("ndaa") or xp.get("ndaa") or infer_ndaa(blob, tags, lenses=_configured_lenses(cfg))
        shares = synd_posts.get(pub_key) or (synd_posts.get(vp_key) if vp_key else None) or {}

        enriched_x = {
            "id": f"pubx_{hashlib.sha1((pub_key or title).encode('utf-8')).hexdigest()[:10]}",
            "title": title,
            "subtitle": subtitle,
            "date": xp.get("date") or "",
            "ts": xp.get("ts") or 0,
            "channel": "x",
            "format": "x-article",
            "workflow": xp.get("workflow") or "write-first",
            "pillar": pillar,
            "section": "X Articles",
            "ndaa": ndaa,
            "url": x_url,
            "pubKey": pub_key,
            "vaultPath": vp_key,
            "wordCount": xp.get("wordCount") or 0,
            "shares": shares,
            "taggedManually": bool(meta),
        }
        enriched_published.append(enriched_x)

        pillar_counts[pillar] = pillar_counts.get(pillar, 0) + 1
        format_counts["x-article"] = format_counts.get("x-article", 0) + 1
        channel_counts["x"] = channel_counts.get("x", 0) + 1
        if ndaa:
            ndaa_counts[ndaa] = ndaa_counts.get(ndaa, 0) + 1
        if enriched_x["ts"] >= cutoff_30d:
            recent_pillar_counts[pillar] = recent_pillar_counts.get(pillar, 0) + 1
            recent_format_counts["x-article"] = recent_format_counts.get("x-article", 0) + 1
            recent_channel_counts["x"] = recent_channel_counts.get("x", 0) + 1

    enriched_published.sort(key=lambda x: (x.get("ts", 0), x.get("date", "")), reverse=True)

    # Combine live Substack posts with vault Published/ archive as match candidates (Substack ONLY)
    vault_pub_archive = _scan_vault_published_archive(force=force_sync)
    live_canon_urls = {_canon_url(p.get("url") or "") for p in substack_match_live if p.get("url")}
    live_norm_titles = {normalize_title(p.get("title") or "") for p in substack_match_live if p.get("title")}
    match_candidates: list[dict[str, Any]] = list(substack_match_live)
    for vp in vault_pub_archive:
        vp_cu = _canon_url(vp.get("url") or "")
        vp_nt = normalize_title(vp.get("title") or "")
        if (vp_cu and vp_cu in live_canon_urls) or (vp_nt and vp_nt in live_norm_titles):
            continue
        match_candidates.append(vp)

    # Reconcile pipeline items against live Substack posts & vault Published archive
    existing_titles = {normalize_title(p["title"]) for p in match_candidates if p.get("title")}
    existing_paths: set[str] = set()
    for xp in x_pub_archive:
        if xp.get("title"):
            nt = normalize_title(xp["title"])
            existing_titles.add(nt)
            existing_titles.add(f"x:{nt}")
        if xp.get("vaultPath"):
            existing_paths.add(xp["vaultPath"])
            existing_paths.add(f"x:{xp['vaultPath']}")

    response_items: list[dict[str, Any]] = []
    auto_reconciled: list[dict[str, Any]] = []
    files_to_sync: list[tuple[str, str, dict[str, Any]]] = []

    with _STATE_LOCK:
        cfg = _load_manager()
        reconcile_dirty = False
        for it in cfg.get("items", []):
            it_loc = _normalize_location(it.get("location"), it.get("vaultPath") or "", stage=str(it.get("stage") or ""))
            nt = normalize_title(it.get("title", ""))
            if nt:
                existing_titles.add(nt)
                if it_loc == "x":
                    existing_titles.add(f"x:{nt}")
            if it.get("docHeading"):
                dh_n = normalize_title(it["docHeading"])
                existing_titles.add(dh_n)
                if it_loc == "x":
                    existing_titles.add(f"x:{dh_n}")
            for pkey in ("vaultPath", "sourcePath"):
                val = it.get(pkey)
                if val:
                    port_val = _to_portable_path(val)
                    existing_paths.add(val)
                    existing_paths.add(port_val)
                    existing_paths.add(_resolve_portable_path(val))
                    if it_loc == "x":
                        existing_paths.add(f"x:{port_val}")

            # Never auto-match Substack live posts against Completed, Permanent Notes, or X Articles
            if it.get("stage") == "completed" or it_loc in ("non-substack", "x"):
                item_copy = dict(it)
                if it_loc == "x" and it.get("stage") == "published":
                    item_copy["livePost"] = {
                        "url": it.get("xUrl") or "",
                        "date": it.get("publishedDate") or "",
                        "title": it.get("title") or "",
                        "source": "x-vault",
                    }
                response_items.append(item_copy)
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

    x_profile_url = str(cfg.get("xProfileUrl") or DEFAULT_CONFIG.get("xProfileUrl") or "").strip().rstrip("/")
    x_active_count = sum(
        1 for it in response_items
        if _normalize_location(it.get("location"), it.get("vaultPath") or "") == "x"
        and it.get("stage") not in TERMINAL_STAGES
    )

    return {
        "t": int(now),
        "publicationUrl": pub_url,
        "xProfileUrl": x_profile_url,
        "vaultPath": VAULT,
        "stages": STAGES,
        "locations": LOCATIONS,
        "formats": FORMATS,
        "workflows": WORKFLOWS,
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
            "totalPublished": live.get("totalPublished", len(substack_match_live)),
            "daysSinceLast": days_since_last,
            "lastSync": live.get("t", 0),
        },
        "x": {
            "totalPublished": len(x_pub_archive),
            "activeDrafts": x_active_count,
            "profileUrl": x_profile_url,
        },
        "published": enriched_published,
        "analytics": {
            "pillars": pillar_counts,
            "sections": section_counts,
            "formats": format_counts,
            "channels": channel_counts,
            "ndaa": ndaa_counts,
            "recent30dPillars": recent_pillar_counts,
            "recent30dFormats": recent_format_counts,
            "recent30dChannels": recent_channel_counts,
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
                loc_val = _normalize_location(body.get("location"), str(body.get("vaultPath") or ""), stage=stage_val)
                if loc_val == "non-substack":
                    fmt_val = "note"
                    if stage_val == "published":
                        stage_val = "completed"
                elif loc_val == "x":
                    fmt_val = "x-article"
                wf_raw = str(body.get("workflow") or "").strip().lower()
                wf_val = wf_raw if wf_raw in WORKFLOWS else "write-first"
                comp_date = str(body.get("completedDate") or "").strip()[:10]
                if stage_val == "completed" and not comp_date:
                    comp_date = datetime.date.today().isoformat()
                item: dict[str, Any] = {
                    "id": item_id,
                    "title": title[:160],
                    "subtitle": str(body.get("subtitle") or "").strip()[:240],
                    "stage": stage_val,
                    "location": loc_val,
                    "workflow": wf_val,
                    "format": fmt_val,
                    "pillar": str(body.get("pillar") or "").strip() or _default_pillar_name(cfg),
                    "section": "X Articles" if loc_val == "x" else (str(body.get("section") or "").strip() or _default_section_name(cfg, fmt_val)),
                    "ndaa": str(body.get("ndaa") or ""),
                    "targetDate": str(body.get("targetDate") or "").strip(),
                    "completedDate": comp_date,
                    "completedDestination": str(body.get("completedDestination") or "").strip()[:120],
                    "substackUrl": "" if loc_val == "x" else str(body.get("substackUrl") or "").strip(),
                    "xUrl": str(body.get("xUrl") or (body.get("substackUrl") if loc_val == "x" else "") or "").strip(),
                    "vaultPath": _to_portable_path(str(body.get("vaultPath") or "").strip()),
                    "sourcePath": _to_portable_path(str(body.get("sourcePath") or "").strip()),
                    "notes": str(body.get("notes") or "").strip(),
                    "wordCount": 0,
                    "checklist": {},
                    "spinoffs": body.get("spinoffs") if isinstance(body.get("spinoffs"), dict) else {},
                    "createdAt": datetime.date.today().isoformat(),
                    "updatedAt": int(time.time()),
                }
                if stage_val == "completed" or loc_val == "non-substack":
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
                prev_location = _normalize_location(found.get("location"), found.get("vaultPath") or "", stage=prev_stage)
                req_stage = body.get("stage") if ("stage" in body and body.get("stage") in STAGES) else prev_stage
                req_location = _normalize_location(body.get("location"), found.get("vaultPath") or "", stage=req_stage) if "location" in body else prev_location
                vp_rel_cur = _to_portable_path(found.get("vaultPath") or "")

                is_in_published_archive = (
                    vp_rel_cur.startswith("03_Outputs/Substack/Published/")
                    or vp_rel_cur.startswith("03_Outputs/X/Published/")
                )
                if req_location != prev_location and (prev_stage == "published" or is_in_published_archive):
                    self._send_json({"error": "Published posts cannot be relocated to another channel"}, 400)
                    return
                if req_location == "non-substack" and req_stage == "published":
                    self._send_json({"error": "Permanent Notes use Completed instead of Published"}, 400)
                    return

                for key in ("title", "subtitle", "stage", "location", "workflow", "format", "pillar", "section", "ndaa", "targetDate", "publishedDate", "completedDate", "completedDestination", "substackUrl", "xUrl", "notes", "checklist", "spinoffs"):
                    if key in body:
                        if key == "stage" and body[key] not in STAGES:
                            continue
                        if key == "workflow" and str(body[key] or "").strip().lower() not in WORKFLOWS:
                            continue
                        if key == "location":
                            found[key] = req_location
                        elif key == "completedDestination":
                            found[key] = str(body[key] or "").strip()[:120]
                        elif key == "completedDate":
                            found[key] = str(body[key] or "").strip()[:10]
                        elif key == "xUrl":
                            found[key] = str(body[key] or "").strip()
                        else:
                            found[key] = body[key]
                found["location"] = req_location
                new_stage = str(found.get("stage") or "")
                new_location = req_location
                if new_location == "non-substack" and prev_location != "non-substack":
                    found["format"] = "note"
                elif new_location == "x":
                    found["format"] = "x-article"
                    found["section"] = "X Articles"
                elif new_location == "substack" and found.get("format") == "x-article":
                    found["format"] = "article"
                    if found.get("section") == "X Articles":
                        found["section"] = _default_section_name(cfg, "article")

                if prev_stage == "published" and new_stage != "published":
                    found["ignoreAutoPublish"] = True
                elif new_stage == "published":
                    found.pop("ignoreAutoPublish", None)
                    if not str(found.get("publishedDate") or "").strip():
                        found["publishedDate"] = datetime.date.today().isoformat()
                elif new_stage == "completed" or new_location == "non-substack":
                    found["ignoreAutoPublish"] = True
                    if new_stage == "completed" and not str(found.get("completedDate") or "").strip():
                        found["completedDate"] = datetime.date.today().isoformat()
                elif prev_location == "non-substack" and new_location in ("substack", "x"):
                    found.pop("ignoreAutoPublish", None)

                relocated = False
                if new_location != prev_location and found.get("vaultPath"):
                    relocated, _ = _relocate_item_for_location(found, new_location, cfg=cfg)
                    _BRAIN_CACHE["t"] = 0.0

                found["updatedAt"] = int(time.time())
                if body.get("createVaultDraft") and not found.get("vaultPath"):
                    found["vaultPath"] = _create_vault_draft(found, cfg=cfg)
                    found["queueGroup"] = _queue_group_for_rel(found["vaultPath"])
                if found.get("vaultPath"):
                    _update_vault_frontmatter(found["vaultPath"], found)
                if found.get("sourcePath"):
                    upstream_ch = "x" if new_location == "x" else ("x" if prev_location == "x" and new_location == "non-substack" else "substack")
                    upstream_stage = "permanent" if new_location == "non-substack" else str(found.get("stage") or "")
                    upstream_url = "" if new_location == "non-substack" else str(found.get("xUrl") if upstream_ch == "x" else found.get("substackUrl") or "")
                    _sync_upstream_source(
                        found["sourcePath"],
                        upstream_stage,
                        upstream_url,
                        "" if new_location == "non-substack" else str(found.get("publishedDate") or ""),
                        channel=upstream_ch,
                    )
                _save_manager(cfg)
            self._send_json({"ok": True, "item": found, "relocated": relocated})
            return

        if path == "/api/items/publish-x":
            item_id = str(body.get("id") or "")
            x_url = str(body.get("xUrl") or "").strip()
            pub_date = str(body.get("publishedDate") or "").strip()[:10]
            with _STATE_LOCK:
                cfg = _load_manager()
                found = next((x for x in cfg["items"] if x.get("id") == item_id), None)
                if not found:
                    self._send_json({"error": "Item not found"}, 404)
                    return
                if _normalize_location(found.get("location"), found.get("vaultPath") or "") != "x":
                    self._send_json({"error": "Item is not an X Article"}, 400)
                    return
                moved, dest_rel = _publish_x_item(found, x_url=x_url, published_date=pub_date)
                _save_manager(cfg)
            self._send_json({"ok": True, "moved": moved, "publishedPath": dest_rel, "item": found})
            return

        if path == "/api/items/adapt-x":
            src_id = str(body.get("id") or "").strip()
            with _STATE_LOCK:
                cfg = _load_manager()
                src_item = next((x for x in cfg["items"] if x.get("id") == src_id), None) if src_id else None
                title = str(body.get("title") or (src_item.get("title") if src_item else "") or "").strip()
                if not title:
                    self._send_json({"error": "Title or source item is required"}, 400)
                    return
                subtitle = str(body.get("subtitle") or (src_item.get("subtitle") if src_item else "") or "").strip()
                pillar = str(body.get("pillar") or (src_item.get("pillar") if src_item else "") or _default_pillar_name(cfg)).strip()
                ndaa = str(body.get("ndaa") or (src_item.get("ndaa") if src_item else "") or "").strip()
                src_path = _to_portable_path(str(body.get("vaultPath") or (src_item.get("vaultPath") if src_item else "") or ""))

                # If adapting from a published Substack post without vaultPath, try to match local 03_Outputs/Substack/Published/
                if not src_path:
                    pub_url = str(body.get("url") or (src_item.get("substackUrl") if src_item else "") or "").strip()
                    norm_t = normalize_title(title)
                    canon_u = _canon_url(pub_url)
                    for vp in _scan_vault_published_archive(force=False):
                        if (canon_u and _canon_url(vp.get("url") or "") == canon_u) or (norm_t and normalize_title(vp.get("title") or "") == norm_t):
                            src_path = _to_portable_path(vp.get("vaultPublishedPath") or "")
                            break

                notes_bits = []
                pub_url = str(body.get("url") or (src_item.get("substackUrl") if src_item else "") or "").strip()
                if pub_url:
                    notes_bits.append(f"Adapted from Substack: {pub_url}")
                if src_item and src_item.get("notes"):
                    notes_bits.append(str(src_item["notes"]))

                new_item: dict[str, Any] = {
                    "id": f"item_{int(time.time() * 1000)}",
                    "title": title[:160],
                    "subtitle": subtitle[:240],
                    "stage": "outline",
                    "location": "x",
                    "workflow": "cross-post",
                    "format": "x-article",
                    "pillar": pillar,
                    "section": "X Articles",
                    "ndaa": ndaa,
                    "targetDate": "",
                    "publishedDate": "",
                    "completedDate": "",
                    "completedDestination": "",
                    "substackUrl": "",
                    "xUrl": "",
                    "vaultPath": "",
                    "sourcePath": src_path,
                    "notes": "\n\n".join(notes_bits).strip(),
                    "wordCount": 0,
                    "checklist": {},
                    "spinoffs": {},
                    "createdAt": datetime.date.today().isoformat(),
                    "updatedAt": int(time.time()),
                }
                new_item["vaultPath"] = _create_vault_draft(new_item, cfg=cfg)
                new_item["queueGroup"] = _queue_group_for_rel(new_item["vaultPath"])
                abs_new = _resolve_portable_path(new_item["vaultPath"])
                if os.path.isfile(abs_new):
                    try:
                        with open(abs_new, encoding="utf-8", errors="ignore") as nf:
                            _, nb = parse_frontmatter(nf.read())
                        new_item["wordCount"] = len(nb.split())
                    except OSError:
                        pass
                cfg["items"].insert(0, new_item)
                if src_item is not None:
                    src_item.setdefault("spinoffs", {})["xArticle"] = True
                    src_item["updatedAt"] = int(time.time())
                _save_manager(cfg)
            _BRAIN_CACHE["t"] = 0.0
            self._send_json({"ok": True, "item": new_item}, 201)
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

        if path == "/api/items/move-permanent":
            # Move a non-Substack keeper out of 03_Outputs/Substack/ into 05_Knowledge_Base/Permanent Notes/,
            # clean Substack-only frontmatter, set substack_status: not-for-substack, log in change-log.md,
            # back-sync any linked source note, and remove the card from Studio.
            item_id = str(body.get("id") or "")
            reason = str(body.get("reason") or "").strip()
            with _STATE_LOCK:
                cfg = _load_manager()
                found = next((x for x in cfg["items"] if x.get("id") == item_id), None)
                if not found:
                    self._send_json({"error": "Item not found"}, 404)
                    return
                snap = dict(found)
                vp_rel = _to_portable_path(snap.get("vaultPath") or "")
                if (
                    vp_rel.startswith("03_Outputs/Substack/Published/")
                    or vp_rel.startswith("03_Outputs/X/Published/")
                    or snap.get("stage") == "published"
                ):
                    self._send_json({"error": "Published posts cannot be moved to Permanent Notes"}, 400)
                    return
                moved, permanent_path = _move_item_to_permanent_notes(snap, reason=reason)
                cfg["items"] = [x for x in cfg["items"] if x.get("id") != item_id]
                moves_list = cfg.setdefault("permanentNoteMoves", [])
                moves_list.insert(0, {
                    "id": snap.get("id") or "",
                    "title": snap.get("title") or "",
                    "originalVaultPath": snap.get("vaultPath") or "",
                    "permanentPath": permanent_path,
                    "sourcePath": snap.get("sourcePath") or "",
                    "reason": reason,
                    "movedAt": datetime.date.today().isoformat(),
                })
                _save_manager(cfg)
            _BRAIN_CACHE["t"] = 0.0
            self._send_json({"ok": True, "moved": moved, "permanentPath": permanent_path})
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
            key = str(body.get("key") or body.get("url") or "").strip()
            if not key:
                self._send_json({"error": "URL or archive key required"}, 400)
                return
            with _STATE_LOCK:
                cfg = _load_manager()
                meta = cfg.setdefault("publishedMeta", {}).setdefault(key, {})
                for field in ("pillar", "section", "ndaa", "format"):
                    if field in body:
                        meta[field] = str(body[field] or "")
                _save_manager(cfg)
            self._send_json({"ok": True})
            return

        if path == "/api/published/share":
            key = str(body.get("key") or body.get("url") or "").strip()
            platform = str(body.get("platform") or "").strip()
            undo = bool(body.get("undo", False))
            valid_key = key.startswith("https://") or key.startswith("03_Outputs/X/Published/")
            if not valid_key or platform not in ("linkedin", "x"):
                self._send_json({"error": "Invalid share request"}, 400)
                return
            with _STATE_LOCK:
                synd = _load_syndication()
                posts = synd.setdefault("posts", {})
                entry = posts.setdefault(key, {})
                if undo:
                    entry.pop(platform, None)
                    if not entry:
                        posts.pop(key, None)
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
                        "locations": full_state.get("locations") or LOCATIONS,
                        "workflows": full_state.get("workflows") or WORKFLOWS,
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
            prefer_write = False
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
            mango_layout_ctx = _prepare_mango_editor_layout(env, cmd) if (real_local and prefer_write) else None
            try:
                proc = subprocess.Popen(
                    cmd,
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except OSError as e:
                self._send_json({"error": f"Failed to launch opener: {e}"}, 500)
                return
            if mango_layout_ctx:
                _schedule_mango_editor_layout(mango_layout_ctx, env, proc)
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

# Default share of the side-by-side split width allocated to the Markdown editor
# when opened from bnleez Press (~1278px / 1902px = 67.2% vs ~624px / 32.8% for Press).
DEFAULT_EDITOR_WIDTH_RATIO = 0.672
_EDITOR_LAYOUT_LOCK = threading.Lock()
_EDITOR_LAYOUT_SEQ = 0


def _editor_width_ratio(env: dict[str, str]) -> float | None:
    """Resolve target Markdown editor width share (or None when disabled)."""
    raw = (
        env.get("BNLEEZ_PRESS_EDITOR_WIDTH_RATIO")
        or env.get("SUBSTACK_STUDIO_EDITOR_WIDTH_RATIO")
        or ""
    ).strip().lower()
    if not raw:
        return DEFAULT_EDITOR_WIDTH_RATIO
    if raw in ("0", "off", "false", "no", "none", "disable", "disabled"):
        return None
    try:
        val = float(raw)
    except ValueError:
        return DEFAULT_EDITOR_WIDTH_RATIO
    if val <= 0:
        return None
    if 1.0 < val <= 90.0:
        val /= 100.0
    return max(0.35, min(0.85, val))


def _mmsg_bin(env: dict[str, str]) -> str | None:
    if not env.get("MANGO_INSTANCE_SIGNATURE"):
        return None
    return shutil.which("mmsg", path=env.get("PATH"))


def _mmsg_json(mmsg_bin: str, args: list[str], env: dict[str, str], timeout: float = 1.5) -> dict[str, Any] | None:
    try:
        out = subprocess.check_output(
            [mmsg_bin, *args],
            env=env,
            text=True,
            timeout=timeout,
            stderr=subprocess.DEVNULL,
        )
        data = json.loads(out)
        return data if isinstance(data, dict) else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def _is_tiled_visible_client(client: dict[str, Any]) -> bool:
    return (
        bool(client.get("is_visible"))
        and not client.get("is_floating")
        and not client.get("is_fullscreen")
        and not client.get("is_maximized")
        and not client.get("is_minimized")
    )


def _is_bnleez_press_client(client: dict[str, Any]) -> bool:
    title = str(client.get("title") or "").lower()
    appid = str(client.get("appid") or "").lower()
    return (
        "bnleez press" in title
        or "substack studio" in title
        or "127.0.0.1" in appid
        or "localhost" in appid
    )


def _find_press_client(clients: list[dict[str, Any]]) -> dict[str, Any] | None:
    matches = [c for c in clients if _is_tiled_visible_client(c) and _is_bnleez_press_client(c)]
    if not matches:
        return None
    for c in matches:
        if c.get("is_focused"):
            return c
    return matches[0]


def _editor_appid_hints(cmd: list[str]) -> set[str]:
    base = os.path.basename(cmd[0]).lower() if cmd else ""
    if base in ("", "xdg-open", "gio", "open"):
        return {"omawrite"}
    return {base}


def _active_tag_and_layout(
    monitors: list[dict[str, Any]],
    monitor_name: str,
    client_tags: list[int],
) -> tuple[int | None, str]:
    for mon in monitors:
        if mon.get("name") != monitor_name:
            continue
        active_tags = [int(t) for t in (mon.get("active_tags") or [])]
        shared = [t for t in active_tags if t in client_tags]
        if not shared:
            return None, ""
        tag_idx = shared[0]
        layout_sym = str(mon.get("layout_symbol") or "")
        for tag_info in mon.get("tags") or []:
            if tag_info.get("index") == tag_idx and tag_info.get("layout"):
                layout_sym = str(tag_info["layout"])
                break
        return tag_idx, layout_sym
    return None, ""


def _clients_side_by_side(press_c: dict[str, Any], editor_c: dict[str, Any]) -> bool:
    pw, ph = int(press_c.get("width") or 0), int(press_c.get("height") or 0)
    ew, eh = int(editor_c.get("width") or 0), int(editor_c.get("height") or 0)
    if pw <= 0 or ph <= 0 or ew <= 0 or eh <= 0:
        return False
    px, py = int(press_c.get("x") or 0), int(press_c.get("y") or 0)
    ex, ey = int(editor_c.get("x") or 0), int(editor_c.get("y") or 0)
    v_overlap = min(py + ph, ey + eh) - max(py, ey)
    if v_overlap < min(ph, eh) * 0.5:
        return False
    # Non-overlapping horizontally (small 4px tolerance for borders).
    return (px + pw <= ex + 4) or (ex + ew <= px + 4)


def _select_editor_client(
    clients: list[dict[str, Any]],
    press_id: int,
    monitor_name: str,
    active_tag: int,
    pre_client_ids: set[int],
    launched_pid: int | None,
    appid_hints: set[str],
    allow_existing: bool,
) -> tuple[dict[str, Any] | None, bool]:
    """Return (editor_client, is_new) on the same monitor & active tag as press_id."""
    peers = [
        c for c in clients
        if c.get("id") != press_id
        and _is_tiled_visible_client(c)
        and c.get("monitor") == monitor_name
        and active_tag in (c.get("tags") or [])
    ]
    for c in peers:
        if c.get("id") not in pre_client_ids:
            return c, True
    if isinstance(launched_pid, int) and launched_pid > 0:
        for c in peers:
            if c.get("pid") == launched_pid:
                return c, False
    if allow_existing:
        for c in peers:
            appid = str(c.get("appid") or "").lower()
            if any(h == appid or h in appid for h in appid_hints):
                return c, False
    return None, False


def _prepare_mango_editor_layout(env: dict[str, str], cmd: list[str]) -> dict[str, Any] | None:
    target_ratio = _editor_width_ratio(env)
    if target_ratio is None:
        return None
    mmsg_bin = _mmsg_bin(env)
    if not mmsg_bin:
        return None
    data = _mmsg_json(mmsg_bin, ["get", "all-clients"], env)
    if not data:
        return None
    clients = data.get("clients") or []
    press_c = _find_press_client(clients)
    if not press_c or press_c.get("id") is None:
        return None
    return {
        "mmsg_bin": mmsg_bin,
        "press_id": int(press_c["id"]),
        "pre_client_ids": {int(c["id"]) for c in clients if c.get("id") is not None},
        "appid_hints": _editor_appid_hints(cmd),
        "target_ratio": target_ratio,
    }


def _apply_mango_editor_width(
    mmsg_bin: str,
    env: dict[str, str],
    press_id: int,
    editor_id: int,
    target_ratio: float,
    sleep_fn: Any = time.sleep,
) -> bool:
    """Adjust tiled split width so the Markdown editor takes `target_ratio` of the pair."""
    prev_width: int | None = None
    prev_diff: int | None = None
    sign: int | None = None

    for _ in range(3):
        clients_data = _mmsg_json(mmsg_bin, ["get", "all-clients"], env)
        monitors_data = _mmsg_json(mmsg_bin, ["get", "all-monitors"], env)
        if not clients_data or not monitors_data:
            return False
        clients = clients_data.get("clients") or []
        monitors = monitors_data.get("monitors") or []
        by_id = {c.get("id"): c for c in clients if c.get("id") is not None}
        press_c = by_id.get(press_id)
        editor_c = by_id.get(editor_id)
        if not press_c or not editor_c:
            return False
        if not (_is_tiled_visible_client(press_c) and _is_tiled_visible_client(editor_c)):
            return False
        monitor_name = str(press_c.get("monitor") or "")
        if not monitor_name or editor_c.get("monitor") != monitor_name:
            return False
        active_tag, layout_sym = _active_tag_and_layout(monitors, monitor_name, press_c.get("tags") or [])
        if active_tag is None or active_tag not in (editor_c.get("tags") or []):
            return False

        if layout_sym == "S":
            cur_prop = float(editor_c.get("scroller_proportion") or 0.0)
            if abs(cur_prop - target_ratio) <= 0.02:
                return True
            res = _mmsg_json(
                mmsg_bin,
                ["dispatch", f"set_proportion,{target_ratio:.3f}", f"client,{editor_id}"],
                env,
            )
            return bool(res and res.get("success"))

        if not _clients_side_by_side(press_c, editor_c):
            return False

        tiled_on_tag = [
            c for c in clients
            if _is_tiled_visible_client(c)
            and c.get("monitor") == monitor_name
            and active_tag in (c.get("tags") or [])
        ]
        if len(tiled_on_tag) > 2:
            # Only adjust if Press and Editor are direct horizontal siblings.
            same_row = (
                abs(int(press_c["y"]) - int(editor_c["y"])) <= 20
                and abs(int(press_c["height"]) - int(editor_c["height"])) <= 20
            )
            h_gap = min(
                abs(int(editor_c["x"]) - (int(press_c["x"]) + int(press_c["width"]))),
                abs(int(press_c["x"]) - (int(editor_c["x"]) + int(editor_c["width"]))),
            )
            if not (same_row and h_gap <= 40):
                return False

        cur_width = int(editor_c["width"])
        pair_width = int(press_c["width"]) + cur_width
        if pair_width <= 0:
            return False
        target_width = round(pair_width * target_ratio)
        diff = target_width - cur_width
        if abs(diff) <= 14:
            return True

        if sign is None:
            editor_is_right = int(editor_c["x"]) > int(press_c["x"])
            sign = -1 if editor_is_right else 1
        elif prev_width is not None and prev_diff is not None:
            moved = cur_width - prev_width
            if moved == 0:
                return False
            if moved * prev_diff < 0:
                sign = -sign

        dx = sign * diff
        res = _mmsg_json(
            mmsg_bin,
            ["dispatch", f"resizewin,{dx:+d},+0", f"client,{editor_id}"],
            env,
        )
        if not (res and res.get("success")):
            return False
        prev_width = cur_width
        prev_diff = diff
        sleep_fn(0.08)

    return True


def _schedule_mango_editor_layout(
    ctx: dict[str, Any],
    env: dict[str, str],
    proc: Any,
) -> None:
    global _EDITOR_LAYOUT_SEQ
    with _EDITOR_LAYOUT_LOCK:
        _EDITOR_LAYOUT_SEQ += 1
        seq = _EDITOR_LAYOUT_SEQ

    def _worker() -> None:
        mmsg_bin = ctx["mmsg_bin"]
        press_id = ctx["press_id"]
        pre_client_ids = ctx["pre_client_ids"]
        appid_hints = ctx["appid_hints"]
        target_ratio = ctx["target_ratio"]
        launched_pid = proc.pid if isinstance(getattr(proc, "pid", None), int) else None
        started = time.monotonic()
        deadline = started + 4.0

        while time.monotonic() < deadline:
            if seq != _EDITOR_LAYOUT_SEQ:
                return
            clients_data = _mmsg_json(mmsg_bin, ["get", "all-clients"], env)
            monitors_data = _mmsg_json(mmsg_bin, ["get", "all-monitors"], env)
            if not clients_data or not monitors_data:
                return
            clients = clients_data.get("clients") or []
            monitors = monitors_data.get("monitors") or []
            press_c = next((c for c in clients if c.get("id") == press_id), None)
            if not press_c or not _is_tiled_visible_client(press_c):
                return
            monitor_name = str(press_c.get("monitor") or "")
            active_tag, _ = _active_tag_and_layout(monitors, monitor_name, press_c.get("tags") or [])
            if active_tag is None:
                return

            proc_done = False
            try:
                proc_done = proc.poll() is not None
            except Exception:
                proc_done = False
            allow_existing = proc_done or (time.monotonic() - started >= 0.35)
            editor_c, is_new = _select_editor_client(
                clients,
                press_id,
                monitor_name,
                active_tag,
                pre_client_ids,
                launched_pid,
                appid_hints,
                allow_existing,
            )
            if editor_c and editor_c.get("id") is not None:
                if is_new:
                    time.sleep(0.12)
                if seq != _EDITOR_LAYOUT_SEQ:
                    return
                _apply_mango_editor_width(
                    mmsg_bin,
                    env,
                    press_id,
                    int(editor_c["id"]),
                    target_ratio,
                )
                return
            time.sleep(0.08)

    threading.Thread(target=_worker, name="mango-editor-layout", daemon=True).start()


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

    runtime_dir = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    if not env.get("WAYLAND_DISPLAY"):
        try:
            for name in sorted(os.listdir(runtime_dir)):
                if name.startswith("wayland-") and not name.endswith(".lock"):
                    env["WAYLAND_DISPLAY"] = name
                    env.setdefault("XDG_RUNTIME_DIR", runtime_dir)
                    break
        except OSError:
            pass
    if not env.get("MANGO_INSTANCE_SIGNATURE"):
        try:
            sockets = [
                os.path.join(runtime_dir, name)
                for name in os.listdir(runtime_dir)
                if name.startswith("mango-") and name.endswith(".sock")
            ]
            if sockets:
                sockets.sort(key=lambda p: os.path.getmtime(p), reverse=True)
                env["MANGO_INSTANCE_SIGNATURE"] = sockets[0]
                env.setdefault("XDG_RUNTIME_DIR", runtime_dir)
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
