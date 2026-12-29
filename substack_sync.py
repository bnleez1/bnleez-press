#!/usr/bin/env python3
"""Live Substack reader for bnleez Press™.

Read-only: never posts or stores credentials. Uses public endpoints on the
configured Substack publication URL for published articles/podcasts/videos/notes,
and optionally reads ~/.config/bnleez-press/substack-cookie (connect.sid,
0600 perms) to include live Substack drafts without following redirects.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

HOME = os.path.expanduser("~")
DEFAULT_SUBSTACK_BASE = (
    os.environ.get("BNLEEZ_PRESS_PUBLICATION_URL")
    or os.environ.get("SUBSTACK_STUDIO_PUBLICATION_URL")
    or ""
).strip().rstrip("/")
_PRIMARY_COOKIE_PATH = os.path.join(HOME, ".config", "bnleez-press", "substack-cookie")
_LEGACY_COOKIE_PATH = os.path.join(HOME, ".config", "substack-studio", "substack-cookie")
COOKIE_PATH = (
    os.environ.get("BNLEEZ_PRESS_COOKIE")
    or os.environ.get("SUBSTACK_STUDIO_COOKIE")
    or (_PRIMARY_COOKIE_PATH if os.path.exists(_PRIMARY_COOKIE_PATH) or not os.path.exists(_LEGACY_COOKIE_PATH) else _LEGACY_COOKIE_PATH)
)
CACHE_DIR = os.path.join(HOME, ".cache", "bnleez-press")
SYNC_CACHE = os.path.join(CACHE_DIR, "substack-live.json")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def _clip(s: Any, n: int = 160) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s[: n - 1] + "…" if len(s) > n else s


def _hosts_for_base(base_url: str) -> tuple[str, ...]:
    host = (urllib.parse.urlsplit(base_url).hostname or "").lower()
    if not host:
        return ()
    bare = host[4:] if host.startswith("www.") else host
    return (host, bare, f"www.{bare}")


def substack_link(u: Any, base_url: str = "") -> str:
    s = str(u or "").strip()
    if not s.startswith("https://") or " " in s:
        return ""
    host = (urllib.parse.urlsplit(s).hostname or "").lower()
    allowed = _hosts_for_base(base_url)
    if host in allowed or host == "substack.com" or host.endswith(".substack.com"):
        return s[:400]
    return ""


def read_cookie_status() -> tuple[str | None, str]:
    try:
        st = os.stat(COOKIE_PATH)
    except OSError:
        return None, "unconfigured"
    if st.st_mode & 0o077:
        return None, "insecure"
    try:
        with open(COOKIE_PATH, encoding="utf-8") as f:
            raw = f.read(8192).strip()
    except OSError:
        return None, "unconfigured"
    name = "connect.sid"
    for prefix in ("connect.sid", "substack.sid"):
        if raw.startswith(prefix + "="):
            name, raw = prefix, raw[len(prefix) + 1:]
    if not raw or not re.fullmatch(r"[A-Za-z0-9%._~+/=:-]{10,4000}", raw):
        return None, "invalid"
    return f"{name}={raw}", "ok"


def _get_json(base_url: str, path: str, sid: str | None = None) -> tuple[str, Any]:
    if not base_url.startswith("https://"):
        return "error", None
    opener = urllib.request.build_opener(_NoRedirect)
    headers = {"Accept": "application/json", "User-Agent": "bnleez-press/1.0"}
    if sid:
        headers["Cookie"] = sid
    req = urllib.request.Request(base_url + path, headers=headers)
    try:
        with opener.open(req, timeout=10) as resp:
            return "ok", json.loads(resp.read(4_000_000))
    except urllib.error.HTTPError as e:
        if e.code == 429:
            return "rate_limited", None
        return ("expired" if e.code in (301, 302, 303, 307, 308, 401, 403) else "error"), None
    except (urllib.error.URLError, OSError, ValueError):
        return "error", None


def _parse_date(raw: Any) -> tuple[str, int]:
    s = str(raw or "").strip()
    if not re.match(r"^\d{4}-\d{2}-\d{2}", s):
        return "", 0
    if len(s) == 10:
        try:
            d = datetime.date.fromisoformat(s)
            return s, int(datetime.datetime(d.year, d.month, d.day).timestamp())
        except ValueError:
            return "", 0
    norm = re.sub(r"\.\d+", "", s).replace("Z", "+00:00")
    try:
        dt = datetime.datetime.fromisoformat(norm)
        if dt.tzinfo is not None:
            return dt.astimezone().date().isoformat(), int(dt.timestamp())
        return dt.date().isoformat(), int(dt.timestamp())
    except ValueError:
        return s[:10], 0


def _post_kind(p: dict[str, Any]) -> str:
    ptype = str(p.get("type") or "").strip().lower()
    if p.get("live_stream_id") or p.get("is_live_stream") or ptype in ("live", "livestream", "live_stream"):
        return "live"
    if ptype == "podcast":
        return "podcast"
    if ptype == "video":
        return "video"
    return "article"


def _write_cache(payload: dict[str, Any]) -> None:
    tmp = f"{SYNC_CACHE}.tmp.{os.getpid()}.{threading.get_ident()}"
    try:
        os.makedirs(CACHE_DIR, mode=0o700, exist_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f)
        os.replace(tmp, SYNC_CACHE)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass


def fetch_substack(force: bool = False, max_age: int = 300, publication_url: str = "") -> dict[str, Any]:
    base_url = (publication_url or DEFAULT_SUBSTACK_BASE or "").strip().rstrip("/")
    now = time.time()
    if not base_url or not base_url.startswith("https://") or "example.substack.com" in base_url:
        _, cookie_status = read_cookie_status()
        return {
            "t": int(now),
            "ok": False,
            "cookieStatus": cookie_status,
            "draftsStatus": cookie_status,
            "drafts": [],
            "published": [],
            "totalPublished": 0,
        }

    if not force:
        try:
            with open(SYNC_CACHE, encoding="utf-8") as f:
                cached = json.load(f)
            if (
                isinstance(cached, dict)
                and cached.get("publicationUrl") == base_url
                and now - cached.get("t", 0) < max_age
            ):
                return cached
        except (OSError, ValueError):
            pass

    sid, cookie_status = read_cookie_status()
    drafts: list[dict[str, Any]] = []
    drafts_status = cookie_status

    if sid:
        st, data = _get_json(
            base_url,
            "/api/v1/post_management/drafts?offset=0&limit=30&order_by=draft_updated_at&order_direction=desc",
            sid=sid,
        )
        drafts_status = st
        if st == "ok":
            raw_items = data if isinstance(data, list) else (data.get("posts") if isinstance(data, dict) else [])
            for d in (raw_items or [])[:40]:
                if not isinstance(d, dict) or not isinstance(d.get("id"), int):
                    continue
                date, ts = _parse_date(d.get("draft_updated_at") or d.get("updated_at"))
                drafts.append({
                    "id": str(d["id"]),
                    "title": _clip(d.get("draft_title") or d.get("title") or "Untitled", 140),
                    "subtitle": _clip(d.get("draft_subtitle") or d.get("subtitle") or "", 180),
                    "updated": date,
                    "ts": ts,
                    "kind": _post_kind(d),
                    "sectionId": d.get("section_id"),
                    "url": f"{base_url}/publish/post/{d['id']}",
                })

    published: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    any_ok = False
    post_total = None

    max_posts = 200
    page_size = 40
    use_authed_pub = bool(sid)
    offset = 0
    cursor: str | None = None
    pages_fetched = 0
    while len(published) < max_posts and pages_fetched < 6:
        if pages_fetched > 0:
            time.sleep(0.2)
        p_st, p_data = ("error", None)
        if use_authed_pub:
            p_st, p_data = _get_json(
                base_url,
                f"/api/v1/post_management/published?offset={offset}&limit={page_size}&order_by=post_date&order_direction=desc",
                sid=sid,
            )
            if p_st == "rate_limited":
                break
            if p_st != "ok":
                use_authed_pub = False
        if not use_authed_pub:
            pub_path = f"/api/v1/posts?limit={page_size}"
            if cursor:
                pub_path += "&cursor=" + urllib.parse.quote(cursor, safe="")
            p_st, p_data = _get_json(base_url, pub_path, sid=None)

        if p_st != "ok":
            break
        any_ok = True
        pages_fetched += 1
        posts = p_data if isinstance(p_data, list) else (p_data.get("posts") if isinstance(p_data, dict) else [])
        if isinstance(p_data, dict) and isinstance(p_data.get("total"), int):
            post_total = p_data["total"]
        if not posts:
            break
        added_this_page = 0
        for p in posts:
            if not isinstance(p, dict):
                continue
            date, ts = _parse_date(p.get("post_date") or p.get("published_at"))
            if not date:
                continue
            slug = str(p.get("slug") or "").strip()
            url = substack_link(p.get("canonical_url"), base_url)
            if not url and re.fullmatch(r"[A-Za-z0-9._-]+", slug):
                url = f"{base_url}/p/{slug}"
            if url and url in seen_urls:
                continue
            if url:
                seen_urls.add(url)
            published.append({
                "title": _clip(p.get("title") or p.get("draft_title") or "Untitled", 140),
                "subtitle": _clip(p.get("subtitle") or "", 180),
                "slug": slug,
                "date": date,
                "ts": ts,
                "kind": _post_kind(p),
                "sectionId": p.get("section_id"),
                "url": url,
                "source": "substack",
            })
            added_this_page += 1
        if use_authed_pub:
            if len(posts) < page_size or added_this_page == 0:
                break
            offset += page_size
        else:
            next_cursor = p_data.get("nextCursor") if isinstance(p_data, dict) else None
            if not next_cursor or added_this_page == 0:
                break
            cursor = str(next_cursor)

    # Public Substack Notes
    n_st, n_data = _get_json(base_url, "/api/v1/notes", sid=None)
    if n_st == "ok" and isinstance(n_data, dict):
        any_ok = True
        for entry in (n_data.get("items") or [])[:40]:
            if not isinstance(entry, dict):
                continue
            comment = entry.get("comment")
            if not isinstance(comment, dict):
                continue
            date, ts = _parse_date(comment.get("date"))
            if not date:
                continue
            cid = comment.get("id")
            handle = str(comment.get("handle") or "").strip()
            url = f"https://substack.com/@{handle}/note/c-{cid}" if (cid and handle) else ""
            if url and url in seen_urls:
                continue
            if url:
                seen_urls.add(url)
            body = _clip(comment.get("body") or "", 140)
            if not body:
                continue
            published.append({
                "title": body,
                "subtitle": "",
                "date": date,
                "ts": ts,
                "kind": "note",
                "sectionId": None,
                "url": url,
                "source": "substack",
            })

    published.sort(key=lambda x: (x.get("ts", 0), x.get("date", "")), reverse=True)
    out = {
        "t": int(now),
        "publicationUrl": base_url,
        "ok": any_ok or bool(published),
        "cookieStatus": cookie_status,
        "draftsStatus": drafts_status,
        "drafts": drafts,
        "published": published,
        "totalPublished": max(len(published), post_total or 0),
    }
    if any_ok:
        _write_cache(out)
    return out
