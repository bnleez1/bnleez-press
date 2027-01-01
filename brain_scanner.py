#!/usr/bin/env python3
"""Vault / Open Brain scanner for bnleez Press™.

Scans a Markdown knowledge vault (e.g. Obsidian / Write) plus optional extra
folders and curated topic seeds to surface untapped publishing ideas (article,
x-article, note, podcast, video, live) matched to editorial pillars, channels
(Substack & X Articles), and Substack sections.

Privacy & safety rules:
- Read-only; never modifies or deletes any scanned note.
- Never enters Restricted, Personal_Records, People, Journal, Grades, Roster,
  04_Archive, .obsidian, .trash, or hidden folders.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from typing import Any

HOME = os.path.expanduser("~")


def _env_any(*names: str, default: str = "") -> str:
    for name in names:
        val = os.environ.get(name, "").strip()
        if val:
            return val
    return default


def _discover_default_vault() -> str:
    env_v = _env_any("BNLEEZ_PRESS_VAULT", "SUBSTACK_STUDIO_VAULT")
    if env_v:
        return env_v
    for cand in (
        os.path.join(HOME, "Write"),
        os.path.join(HOME, "Drive", "W", "Write"),
    ):
        if os.path.isdir(cand):
            return cand
    try:
        with open("/proc/mounts", encoding="utf-8", errors="ignore") as f:
            for line in f:
                parts = line.split()
                if len(parts) < 2:
                    continue
                mp = parts[1].replace("\\040", " ")
                cand = os.path.join(mp, "Google Drive", "W", "Write")
                if os.path.isdir(cand):
                    return cand
    except OSError:
        pass
    return os.path.join(HOME, "Write")


def resolve_drive_root(vault_path: str) -> str:
    """Resolve optional external Drive root safely.

    Never falls back to filesystem root (/), /home, or the user's home directory.
    """
    env_drive = _env_any("BNLEEZ_PRESS_DRIVE", "SUBSTACK_STUDIO_DRIVE")
    if env_drive and os.path.isdir(env_drive):
        return os.path.realpath(env_drive)
    home_drive = os.path.join(HOME, "Drive")
    if os.path.isdir(os.path.join(home_drive, "A")):
        return os.path.realpath(home_drive)
    norm = vault_path.replace("\\", "/").rstrip("/")
    if norm.endswith("/W/Write"):
        cand = os.path.realpath(os.path.dirname(os.path.dirname(vault_path)))
        forbidden = {os.path.realpath("/"), os.path.realpath("/home"), os.path.realpath(HOME)}
        if cand not in forbidden and os.path.isdir(cand):
            return cand
    return ""


DEFAULT_VAULT = _discover_default_vault()
DEFAULT_DRIVE = resolve_drive_root(DEFAULT_VAULT)
DEFAULT_TOPICS = _env_any("BNLEEZ_PRESS_TOPICS", "SUBSTACK_STUDIO_TOPICS")

SKIP_NOTE_TYPES = {"moc", "index", "context", "runbook"}

# Directories that must NEVER be scanned, previewed (/api/note), or opened (/api/open)
SENSITIVE_DIRS = {
    "Restricted",
    "Personal_Records",
    "People",
    "Journal",
    "Grades",
    "Roster",
    "Rosters",
    "04_Archive",
    "99_System",
    ".obsidian",
    ".trash",
    ".git",
    ".stfolder",
    ".stversions",
    "node_modules",
}
_SENSITIVE_DIRS_LOWER = {d.lower() for d in SENSITIVE_DIRS}

# Directories skipped by the Open Brain idea scanner (also skips 03_Outputs drafts)
PRIVATE_DIRS = SENSITIVE_DIRS | {"03_Outputs"}


def is_sensitive_rel_path(rel_path: str) -> bool:
    """Return True if a vault-relative path enters any sensitive or hidden directory."""
    norm = str(rel_path or "").replace("\\", "/").strip()
    if not norm:
        return True
    parts = [p for p in norm.split("/") if p]
    if not parts:
        return True
    for part in parts:
        if part in (".", "..") or part.startswith("."):
            return True
        if part in SENSITIVE_DIRS or part.lower() in _SENSITIVE_DIRS_LOWER:
            return True
    return False

PILLAR_KEYWORDS: dict[str, list[str]] = {
    "Core Essays": [
        "essay", "argument", "framework", "thesis", "strategy", "principle",
        "analysis", "theory", "model", "decision", "perspective", "deep dive",
        "reflection", "culture", "craft", "research", "policy",
    ],
    "Guides & Craft": [
        "guide", "how to", "tutorial", "playbook", "workflow", "checklist",
        "template", "step", "practice", "method", "writing", "revision",
        "draft", "feedback", "rubric", "example", "walkthrough", "tips",
    ],
    "Field Notes": [
        "open brain", "obsidian", "markdown", "linux", "tool", "build",
        "script", "automation", "sync", "terminal", "experiment", "field note",
        "recap", "podcast", "obs", "audio", "studio", "github", "agent", "note",
    ],
}

_PILLAR_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "your", "into",
    "about", "more", "than", "their", "our", "all", "are", "not", "you",
    "can", "will", "how", "why", "what", "when", "behind", "across",
}

NDAA_KEYWORDS: dict[str, list[str]] = {
    "Notice": ["notice", "radar", "spot", "pattern", "signal", "diagnos", "observe", "awareness"],
    "Decide": ["decide", "judgment", "choice", "choose", "strategy", "policy", "framework", "when to"],
    "Assess": ["assess", "rubric", "originality", "formative", "grade", "evaluat", "feedback", "check"],
    "Adapt": ["adapt", "revis", "reclaim", "iterat", "build", "workflow", "transform", "dynamic"],
}

FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.DOTALL)


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Minimal, dependency-free YAML frontmatter parser."""
    m = FRONTMATTER_RE.match(text)
    if not m:
        return {}, text
    raw = m.group(1)
    body = text[m.end():]
    data: dict[str, Any] = {}
    current_list_key: str | None = None
    for line in raw.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if re.match(r"^\s*-\s+", line) and current_list_key:
            val = re.sub(r"^\s*-\s+", "", line).strip().strip('"').strip("'")
            if val:
                data.setdefault(current_list_key, []).append(val)
            continue
        kv = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", line)
        if not kv:
            current_list_key = None
            continue
        key, val = kv.group(1).strip(), kv.group(2).strip()
        if val == "" or val == "[]":
            if val == "[]":
                data[key] = []
                current_list_key = None
            else:
                data[key] = []
                current_list_key = key
        elif val.startswith("[") and val.endswith("]"):
            items = [x.strip().strip('"').strip("'") for x in val[1:-1].split(",") if x.strip()]
            data[key] = items
            current_list_key = None
        else:
            data[key] = val.strip('"').strip("'")
            current_list_key = None
    return data, body


def normalize_title(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def clean_filename_title(path: str) -> str:
    stem = os.path.splitext(os.path.basename(path))[0]
    stem = re.sub(r"^\d{4}-\d{2}-\d{2}[_-]", "", stem)
    stem = re.sub(r"^\d{2}\.\d{2}[_-]", "", stem)
    stem = stem.replace("_", " ").strip()
    return stem


def extract_excerpt(body: str, limit: int = 240) -> str:
    lines = []
    for raw in body.splitlines():
        s = raw.strip()
        if not s or s.startswith("#") or s.startswith("![") or s.startswith("---") or s.startswith("> Auto-generated"):
            continue
        s = re.sub(r"\[\[([^\]|]+)\|([^\]]+)\]\]", r"\2", s)
        s = re.sub(r"\[\[([^\]]+)\]\]", r"\1", s)
        s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
        s = re.sub(r"[*_`>]", "", s)
        s = re.sub(r"\s+", " ", s).strip()
        if len(s) >= 20:
            lines.append(s)
        if sum(len(x) for x in lines) >= limit:
            break
    joined = " ".join(lines)
    if len(joined) > limit:
        joined = joined[: limit - 1].rstrip() + "…"
    return joined


def _keywords_for_pillars(pillars: list[dict[str, Any]] | None) -> dict[str, list[str]]:
    if not pillars:
        return PILLAR_KEYWORDS
    builtin_by_low = {k.lower(): v for k, v in PILLAR_KEYWORDS.items()}
    out: dict[str, list[str]] = {}
    for p in pillars:
        if not isinstance(p, dict):
            continue
        name = str(p.get("name") or "").strip()
        if not name:
            continue
        kws: list[str] = []
        if isinstance(p.get("keywords"), list):
            kws.extend(str(k).strip().lower() for k in p["keywords"] if str(k).strip())
        if name.lower() in builtin_by_low:
            kws.extend(builtin_by_low[name.lower()])
        desc_blob = f"{name} {p.get('description') or ''}".lower()
        for tok in re.findall(r"[a-z0-9]{3,}", desc_blob):
            if tok not in _PILLAR_STOPWORDS:
                kws.append(tok)
        # Deduplicate preserving order
        seen: set[str] = set()
        out[name] = [k for k in kws if not (k in seen or seen.add(k))]
    return out or PILLAR_KEYWORDS


def infer_pillar(text_lower: str, tags: list[str], pillars: list[dict[str, Any]] | None = None) -> str:
    kw_map = _keywords_for_pillars(pillars)
    blob = text_lower + " " + " ".join(t.lower() for t in tags)
    scores: dict[str, int] = {}
    for pillar, kws in kw_map.items():
        scores[pillar] = sum(1 for kw in kws if kw in blob)
    best_pillar = max(scores, key=lambda k: scores[k])
    if scores[best_pillar] == 0:
        return next(iter(kw_map.keys()), "Core Essays")
    return best_pillar


def infer_ndaa(text_lower: str, tags: list[str], lenses: list[str] | None = None) -> str:
    blob = text_lower + " " + " ".join(t.lower() for t in tags)
    allowed = [str(x).strip() for x in (lenses or list(NDAA_KEYWORDS.keys())) if str(x).strip()]
    best, best_score = "", 0
    for stage in allowed:
        kws = NDAA_KEYWORDS.get(stage) or [stage.lower()]
        sc = sum(1 for kw in kws if kw in blob)
        if sc > best_score:
            best, best_score = stage, sc
    return best


def infer_format(source_bucket: str, word_count: int, text_lower: str, tags: list[str], target: str = "") -> str:
    tag_blob = " ".join(t.lower() for t in tags)
    if (target or "").strip().lower() == "x" or "x-article" in tag_blob:
        return "x-article"
    if "podcast" in tag_blob or source_bucket == "Podcast Prep" or "episode" in text_lower[:300] or "script" in text_lower[:300]:
        return "podcast"
    if "video" in tag_blob or "youtube" in tag_blob or "screencast" in text_lower[:400] or "obs" in tag_blob:
        return "video"
    if "live" in tag_blob or "livestream" in tag_blob or "webinar" in text_lower[:300]:
        return "live"
    if source_bucket == "Quick Captures" or word_count < 160:
        return "note"
    return "article"


def infer_section(pillar: str, fmt: str, sections: list[dict[str, Any]] | None = None) -> str:
    if fmt == "x-article":
        return "X Articles"
    sec_names = [
        str(s.get("name") or "").strip()
        for s in (sections or [])
        if isinstance(s, dict) and str(s.get("name") or "").strip()
    ]
    if fmt == "note":
        for name in sec_names:
            if name.lower() == "notes":
                return name
        return "Notes"
    pillar_low = (pillar or "").strip().lower()
    if pillar_low and sec_names:
        for name in sec_names:
            nl = name.lower()
            if nl == pillar_low or pillar_low in nl or nl in pillar_low:
                return name
    for name in sec_names:
        if name.lower() != "notes":
            return name
    if pillar_low == "field notes":
        return "Field Notes"
    return "Main"


def stable_id(prefix: str, key: str) -> str:
    return f"{prefix}_{hashlib.sha1(key.encode('utf-8')).hexdigest()[:12]}"


def _is_fuse_mount(path: str) -> bool:
    """Return True if path resides on a FUSE mount (e.g. wickfs/rclone) where deep os.walk is slow."""
    try:
        target = os.path.realpath(path)
        best_mp, best_fstype = "", ""
        with open("/proc/mounts", encoding="utf-8", errors="ignore") as f:
            for line in f:
                parts = line.split()
                if len(parts) < 3:
                    continue
                mp, fstype = parts[1].replace("\\040", " "), parts[2]
                if (target == mp or target.startswith(mp.rstrip("/") + "/")) and len(mp) > len(best_mp):
                    best_mp, best_fstype = mp, fstype
        return best_fstype.startswith("fuse.")
    except OSError:
        return False


def scan_open_brain(
    vault_path: str = DEFAULT_VAULT,
    topics_path: str = DEFAULT_TOPICS,
    existing_titles: set[str] | None = None,
    existing_paths: set[str] | None = None,
    dismissed_ids: set[str] | None = None,
    pillar_counts: dict[str, int] | None = None,
    format_counts: dict[str, int] | None = None,
    limit: int = 80,
    drive_root: str | None = None,
    extra_dirs: list[str] | None = None,
    pillars: list[dict[str, Any]] | None = None,
    sections: list[dict[str, Any]] | None = None,
    lenses: list[str] | None = None,
) -> dict[str, Any]:
    """Scan Open Brain folders + topics.json and return scored idea suggestions."""
    existing_titles = existing_titles or set()
    existing_paths = existing_paths or set()
    dismissed_ids = dismissed_ids or set()
    pillar_counts = pillar_counts or {}
    format_counts = format_counts or {}

    if not os.path.isdir(vault_path):
        return {"available": False, "suggestions": [], "scanned": 0, "sources": []}

    suggestions: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    seen_titles: set[str] = set()
    scanned = 0
    now = time.time()

    # Determine under-served pillars & formats to boost gap-filling suggestions
    all_pillars = list(_keywords_for_pillars(pillars).keys())
    min_pillar_count = min((pillar_counts.get(p, 0) for p in all_pillars), default=0)
    underserved_pillars = {p for p in all_pillars if pillar_counts.get(p, 0) <= min_pillar_count + 1}

    all_formats = ["article", "x-article", "note", "podcast", "video", "live"]
    min_fmt_count = min((format_counts.get(f, 0) for f in all_formats), default=0)
    underserved_formats = {f for f in all_formats if format_counts.get(f, 0) <= min_fmt_count + 1}

    _TERMINAL_STATUSES = {"published", "archived", "archive", "retired", "completed", "done"}
    _TERMINAL_SUBSTACK = _TERMINAL_STATUSES | {"skipped", "not-for-substack"}
    _TERMINAL_X = _TERMINAL_STATUSES | {"skipped", "not-for-x"}
    _ACTIVE_CHANNEL_STATUSES = {"idea", "outline", "draft", "ready"}

    def resolve_channel_eligibility(fm: dict[str, Any], bucket: str) -> tuple[bool, str, list[str], str, str, bool]:
        """Determine whether a note is eligible for Substack and/or X Articles.

        Returns (eligible, suggested_location, pub_destinations, sub_status, x_status, x_adaptation).
        """
        status = str(fm.get("status") or "").strip().lower()
        sub_status = str(fm.get("substack_status") or "").strip().lower()
        x_status = str(fm.get("x_status") or "").strip().lower()
        target_fm = str(fm.get("target") or "").strip().lower()
        fmt_fm = str(fm.get("format") or fm.get("content_type") or "").strip().lower()
        pub_flag = str(fm.get("publish") or "").strip().lower()

        if status in ("archived", "archive", "retired", "completed", "done"):
            return False, "substack", [], sub_status, x_status, False

        raw_dests = fm.get("destinations")
        dest_list = [str(d).strip().lower() for d in raw_dests if str(d).strip()] if isinstance(raw_dests, list) else []
        has_dest_list = isinstance(raw_dests, list)

        wants_x = (
            "x" in dest_list
            or target_fm == "x"
            or fmt_fm == "x-article"
            or x_status in _ACTIVE_CHANNEL_STATUSES
        )
        wants_sub = (
            "substack" in dest_list
            or target_fm == "substack"
            or sub_status in _ACTIVE_CHANNEL_STATUSES
        )

        sub_blocked = status == "published" or sub_status in _TERMINAL_SUBSTACK
        x_blocked = x_status in _TERMINAL_X

        # Dual-channel adaptation: already published on Substack, still open for X Articles
        if sub_blocked and wants_x and not x_blocked:
            pub_dests = [d for d in ("substack", "x") if d in dest_list] or ["x"]
            return True, "x", pub_dests, sub_status, x_status, True

        if sub_blocked and not wants_x:
            return False, "substack", [], sub_status, x_status, False

        if wants_x and x_blocked and not wants_sub:
            return False, "x", [], sub_status, x_status, False

        if bucket == "Permanent Notes":
            if pub_flag != "true" and sub_status not in _ACTIVE_CHANNEL_STATUSES and x_status not in _ACTIVE_CHANNEL_STATUSES:
                return False, "substack", [], sub_status, x_status, False

        if bucket == "Concepts & Themes":
            if has_dest_list and not ("substack" in dest_list or "x" in dest_list):
                return False, "substack", [], sub_status, x_status, False
            if pub_flag == "false" and not sub_status and not x_status:
                return False, "substack", [], sub_status, x_status, False

        if wants_x and not wants_sub and not x_blocked:
            suggested_loc = "x"
        elif wants_sub and not sub_blocked:
            suggested_loc = "substack"
        elif wants_x and not x_blocked:
            suggested_loc = "x"
        else:
            suggested_loc = "substack"

        pub_dests = [d for d in ("substack", "x") if d in dest_list]
        if not pub_dests:
            pub_dests = [suggested_loc]
        return True, suggested_loc, pub_dests, sub_status, x_status, False

    def add_candidate(
        *,
        path: str,
        rel_path: str,
        source_bucket: str,
        title: str,
        excerpt: str,
        fmt: str,
        pillar: str,
        ndaa: str,
        section: str,
        tags: list[str],
        mtime: float,
        word_count: int,
        curated: bool = False,
        substack_status: str = "",
        x_status: str = "",
        suggested_location: str = "substack",
        destinations: list[str] | None = None,
        x_adaptation: bool = False,
    ) -> None:
        norm_t = normalize_title(title)
        if not norm_t or len(norm_t) < 4:
            return
        # For dual-channel X adaptations, allow matching a Substack-published title unless already tracked for X
        if not x_adaptation:
            if path in existing_paths or rel_path in existing_paths or norm_t in existing_titles:
                return
        else:
            if f"x:{norm_t}" in existing_titles or f"x:{rel_path}" in existing_paths:
                return
        if path in seen_paths or rel_path in seen_paths or norm_t in seen_titles:
            return
        sid = stable_id("idea", rel_path or path or norm_t)
        legacy_sid = stable_id("idea", path or norm_t)
        if sid in dismissed_ids or legacy_sid in dismissed_ids:
            return

        seen_paths.add(path)
        if rel_path:
            seen_paths.add(rel_path)
        seen_titles.add(norm_t)

        # Scoring: curated + readiness + recency + richness + pillar/format gap boost
        age_days = max(0.0, (now - mtime) / 86400.0) if mtime else 365.0
        recency = max(0.0, 30.0 - min(age_days, 180.0) * 0.15)
        richness = min(20.0, word_count / 40.0) if word_count > 30 else 4.0
        gap_boost = (14.0 if pillar in underserved_pillars else 0.0) + (8.0 if fmt in underserved_formats else 0.0)
        curated_boost = 28.0 if curated else 0.0
        readiness_map = {
            "ready": 24.0,
            "draft": 18.0,
            "outline": 14.0,
            "recorded": 16.0,
        }
        readiness_boost = max(
            readiness_map.get(substack_status.lower(), 0.0),
            readiness_map.get(x_status.lower(), 0.0),
        )
        if x_adaptation:
            readiness_boost = max(readiness_boost, 16.0)
        bucket_boost = {
            "Curated Open Brain": 18.0,
            "Podcast Prep": 14.0,
            "Quick Captures": 12.0,
            "Projects": 9.0,
            "Concepts & Themes": 8.0,
            "Extra Sources": 7.0,
            "Permanent Notes": 6.0,
        }.get(source_bucket, 5.0)

        reasons = []
        if curated:
            reasons.append("Curated seed")
        if x_adaptation:
            reasons.append("Ready for X adaptation")
        if x_status.lower() in ("ready", "draft", "outline"):
            reasons.append(f"X {x_status.lower()}")
        if substack_status.lower() in ("ready", "draft", "outline") and not x_adaptation:
            reasons.append(f"Substack {substack_status.lower()}")
        if pillar in underserved_pillars:
            reasons.append(f"Balances {pillar}")
        if fmt in underserved_formats:
            reasons.append(f"Adds {fmt}")
        if age_days <= 21:
            reasons.append("Recently edited")
        if word_count >= 400:
            reasons.append(f"Rich draft material ({word_count}w)")

        suggestions.append({
            "id": sid,
            "title": title[:140],
            "excerpt": excerpt,
            "path": rel_path or path,
            "relPath": rel_path,
            "sourceBucket": source_bucket,
            "suggestedFormat": fmt,
            "suggestedLocation": suggested_location,
            "destinations": destinations or [suggested_location],
            "suggestedPillar": pillar,
            "suggestedNdaa": ndaa,
            "suggestedSection": section,
            "tags": tags[:6],
            "wordCount": word_count,
            "mtime": int(mtime) if mtime else 0,
            "curated": curated,
            "substackStatus": substack_status,
            "xStatus": x_status,
            "score": round(curated_boost + readiness_boost + bucket_boost + recency + richness + gap_boost, 1),
            "reasons": reasons[:3],
        })

    # 1. Curated seeds from topics.json
    if os.path.isfile(topics_path):
        try:
            with open(topics_path, encoding="utf-8") as f:
                tdata = json.load(f)
            for item in (tdata.get("topics") or []):
                if not isinstance(item, dict):
                    continue
                rel = str(item.get("relPath") or "").strip()
                full = os.path.join(vault_path, rel) if rel else str(item.get("path") or "").strip()
                title = str(item.get("title") or "").strip() or clean_filename_title(full)
                fmt = str(item.get("format") or "article").lower()
                if fmt == "guide":
                    fmt = "article"
                excerpt, words, tags, mtime = "", 0, [], 0.0
                sug_loc = "x" if str(item.get("location") or item.get("target") or "").strip().lower() == "x" or fmt == "x-article" else "substack"
                pub_dests = [sug_loc]
                sub_st, x_st, x_adapt = "", "", False
                if full and os.path.isfile(full):
                    real_vault = os.path.realpath(vault_path)
                    real_full = os.path.realpath(full)
                    if not real_full.startswith(real_vault + os.sep):
                        continue
                    rel_check = os.path.relpath(real_full, real_vault).replace(os.sep, "/")
                    if is_sensitive_rel_path(rel_check):
                        continue
                    try:
                        mtime = os.path.getmtime(real_full)
                        with open(real_full, encoding="utf-8", errors="ignore") as nf:
                            raw = nf.read(16000)
                        fm, body = parse_frontmatter(raw)
                        if str(fm.get("visibility") or "").strip().lower() == "restricted":
                            continue
                        cur_bucket = "Permanent Notes" if rel_check.startswith("05_Knowledge_Base/Permanent Notes/") else "Curated Open Brain"
                        eligible, sug_loc, pub_dests, sub_st, x_st, x_adapt = resolve_channel_eligibility(fm, cur_bucket)
                        if not eligible:
                            continue
                        if sug_loc == "x":
                            fmt = "x-article"
                        excerpt = extract_excerpt(body)
                        words = len(body.split())
                        if isinstance(fm.get("tags"), list):
                            tags = [str(t) for t in fm["tags"]]
                    except OSError:
                        pass
                blob = (title + " " + excerpt).lower()
                pillar = infer_pillar(blob, tags, pillars=pillars)
                ndaa = infer_ndaa(blob, tags, lenses=lenses)
                add_candidate(
                    path=full,
                    rel_path=rel,
                    source_bucket="Curated Open Brain",
                    title=title,
                    excerpt=excerpt,
                    fmt=fmt,
                    pillar=pillar,
                    ndaa=ndaa,
                    section=infer_section(pillar, fmt, sections=sections),
                    tags=tags,
                    mtime=mtime,
                    word_count=words,
                    curated=True,
                    substack_status=sub_st,
                    x_status=x_st,
                    suggested_location=sug_loc,
                    destinations=pub_dests,
                    x_adaptation=x_adapt,
                )
        except (OSError, ValueError):
            pass

    # 2. Vault folders (scan all eligible Concepts_&_Themes notes instead of truncating at 60)
    scan_targets = [
        (os.path.join(vault_path, "01_Inbox/Quick_Captures"), "Quick Captures", 25, False),
        (os.path.join(vault_path, "02_Creation/Podcast_Prep"), "Podcast Prep", 25, False),
        (os.path.join(vault_path, "02_Creation/Concepts_&_Themes"), "Concepts & Themes", 600, False),
        (os.path.join(vault_path, "02_Creation/Projects"), "Projects", 40, False),
        (os.path.join(vault_path, "05_Knowledge_Base/Permanent Notes"), "Permanent Notes", 35, False),
    ]

    # Include optional extra directories from config or BNLEEZ_PRESS_EXTRA_DIRS env var
    resolved_drive = drive_root if drive_root is not None else resolve_drive_root(vault_path)
    force_fuse_spokes = _env_any("BNLEEZ_PRESS_SCAN_FUSE_SPOKES", "SUBSTACK_STUDIO_SCAN_FUSE_SPOKES") == "1"
    raw_extra = _env_any("BNLEEZ_PRESS_EXTRA_DIRS", "SUBSTACK_STUDIO_EXTRA_DIRS")
    env_extra = [p.strip() for p in raw_extra.split(os.pathsep) if p.strip()]
    all_extra = list(extra_dirs or []) + env_extra
    if all_extra and (force_fuse_spokes or not _is_fuse_mount(resolved_drive or vault_path)):
        for raw_dir in all_extra:
            p = raw_dir if os.path.isabs(raw_dir) else os.path.join(resolved_drive or vault_path, raw_dir)
            if os.path.isdir(p):
                scan_targets.append((p, "Extra Sources", 12, bool(resolved_drive and p.startswith(resolved_drive))))

    for root_dir, bucket, max_per_bucket, is_drive_spoke in scan_targets:
        if not os.path.isdir(root_dir):
            continue
        files: list[tuple[float, str]] = []
        for dirpath, dirnames, filenames in os.walk(root_dir):
            dirnames[:] = [
                d for d in dirnames
                if not d.startswith(".") and not d.startswith("_") and d not in PRIVATE_DIRS
            ]
            for fn in filenames:
                if not fn.endswith(".md"):
                    continue
                if fn.startswith("_") or fn in ("README.md", "AGENTS.md", "BRAIN_MAP.md") or "(conflict " in fn:
                    continue
                full = os.path.join(dirpath, fn)
                try:
                    st = os.stat(full)
                    if st.st_size < 180:
                        continue
                    files.append((st.st_mtime, full))
                except OSError:
                    continue

        files.sort(key=lambda x: x[0], reverse=True)
        for mtime, full in files[:max_per_bucket]:
            scanned += 1
            try:
                with open(full, encoding="utf-8", errors="ignore") as f:
                    raw = f.read(16000)
            except OSError:
                continue
            fm, body = parse_frontmatter(raw)
            if str(fm.get("visibility") or "").strip().lower() == "restricted":
                continue
            note_type = str(fm.get("type") or "").strip().lower()
            if note_type in SKIP_NOTE_TYPES:
                continue
            eligible, sug_loc, pub_dests, sub_status, x_status, x_adapt = resolve_channel_eligibility(fm, bucket)
            if not eligible:
                continue
            title = str(fm.get("title") or "").strip() or clean_filename_title(full)
            if not title or title.lower().startswith("untitled"):
                continue
            excerpt = str(fm.get("summary") or fm.get("subtitle") or "").strip() or extract_excerpt(body)
            words = len(body.split())
            if bucket == "Concepts & Themes" and words < 150 and sub_status not in ("ready", "draft", "outline") and x_status not in ("ready", "draft", "outline"):
                continue
            tags = [str(t) for t in fm["tags"]] if isinstance(fm.get("tags"), list) else []
            blob = (title + " " + excerpt + " " + body[:1200]).lower()
            pillar = str(fm.get("pillar") or "").strip() or infer_pillar(blob, tags, pillars=pillars)
            ndaa = str(fm.get("ndaa") or "").strip() or infer_ndaa(blob, tags, lenses=lenses)
            if sug_loc == "x":
                fmt = "x-article"
            else:
                fmt = str(fm.get("content_type") or "").strip().lower() or infer_format(bucket, words, blob, tags, target=str(fm.get("target") or ""))
            section = "X Articles" if sug_loc == "x" else (str(fm.get("newsletter_section") or "").strip() or infer_section(pillar, fmt, sections=sections))
            try:
                if is_drive_spoke:
                    rel_path = "drive:" + os.path.relpath(full, resolved_drive).replace(os.sep, "/")
                else:
                    rel_path = os.path.relpath(full, vault_path).replace(os.sep, "/")
            except ValueError:
                rel_path = full

            add_candidate(
                path=full,
                rel_path=rel_path,
                source_bucket=bucket,
                title=title,
                excerpt=excerpt,
                fmt=fmt,
                pillar=pillar,
                ndaa=ndaa,
                section=section,
                tags=tags,
                mtime=mtime,
                word_count=words,
                curated=False,
                substack_status=sub_status,
                x_status=x_status,
                suggested_location=sug_loc,
                destinations=pub_dests,
                x_adaptation=x_adapt,
            )

    suggestions.sort(key=lambda s: s["score"], reverse=True)
    buckets = sorted({s["sourceBucket"] for s in suggestions})
    return {
        "available": True,
        "scanned": scanned,
        "underservedPillars": sorted(underserved_pillars),
        "underservedFormats": sorted(underserved_formats),
        "sources": buckets,
        "suggestions": suggestions[:limit],
    }
