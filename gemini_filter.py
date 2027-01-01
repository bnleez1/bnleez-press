#!/usr/bin/env python3
"""Gemini Pro search & filter tailoring integration for bnleez Press™.

Supports three authentication paths (zero external Python dependencies):
1. Google AI Studio Gemini API key (~/.config/bnleez-press/gemini-key, 0600 perms,
   or GEMINI_API_KEY / GOOGLE_API_KEY env var) — fastest direct HTTPS calls.
2. Antigravity CLI (`agy`) authenticated with your Google / Gemini Pro subscription —
   zero separate API key required (replaces retired individual Gemini CLI OAuth).
3. Gemini CLI (`gemini`) when configured with GCP/Vertex or an API key.

Privacy: Only compact, non-restricted catalog metadata (titles, tags, pillars,
word counts, short excerpts) is sent. Restricted paths and private notes are never
passed to Gemini.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from typing import Any

HOME = os.path.expanduser("~")
KEY_DIR = os.path.join(HOME, ".config", "bnleez-press")
KEY_FILE = os.path.join(KEY_DIR, "gemini-key")
_LEGACY_KEY_FILE = os.path.join(HOME, ".config", "substack-studio", "gemini-key")

DEFAULT_MODEL = "gemini-2.5-pro"
SUPPORTED_MODELS: list[dict[str, str]] = [
    {
        "id": "gemini-2.5-pro",
        "label": "Gemini 2.5 Pro",
        "description": "Best semantic reasoning for complex multi-criteria filter tailoring.",
    },
    {
        "id": "gemini-2.5-flash",
        "label": "Gemini 2.5 Flash",
        "description": "Fast, low-latency filter generation with higher free-tier quota.",
    },
    {
        "id": "gemini-3.1-pro-preview",
        "label": "Gemini 3.1 Pro Preview",
        "description": "Latest Pro preview model for deep topic matching.",
    },
]

_FALLBACK_MODEL = "gemini-2.5-flash"

# Map Studio's model selector IDs to Antigravity CLI (`agy`) model IDs
_AGY_MODEL_MAP: dict[str, tuple[str, str]] = {
    "gemini-2.5-pro": ("gemini-4-neon-low", "low"),
    "gemini-2.5-flash": ("gemini-4-carbon-low", "low"),
    "gemini-3.1-pro-preview": ("gemini-4-neon-medium", "medium"),
}


def _search_path() -> str:
    extra = [
        os.path.join(HOME, ".local", "bin"),
        os.path.join(HOME, ".npm-global", "bin"),
        os.path.join(HOME, ".local", "share", "mise", "shims"),
        "/usr/local/bin",
        "/usr/bin",
        "/bin",
    ]
    cur = os.environ.get("PATH", "")
    parts = [p for p in cur.split(os.pathsep) if p]
    for e in extra:
        if e not in parts:
            parts.append(e)
    return os.pathsep.join(parts)


def find_agy_cli() -> str | None:
    return shutil.which("agy", path=_search_path())


def find_gemini_cli() -> str | None:
    return shutil.which("gemini", path=_search_path())


def read_api_key() -> tuple[str | None, str, str]:
    """Return (api_key_or_none, status, source)."""
    for env_name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        val = (os.environ.get(env_name) or "").strip()
        if val and len(val) >= 16:
            return val, "ok", f"env:{env_name}"

    active_key_file = KEY_FILE if os.path.exists(KEY_FILE) or not os.path.exists(_LEGACY_KEY_FILE) else _LEGACY_KEY_FILE
    try:
        st = os.stat(active_key_file)
    except OSError:
        return None, "unconfigured", ""

    if st.st_mode & 0o077:
        return None, "insecure", active_key_file

    try:
        with open(active_key_file, encoding="utf-8") as f:
            raw = f.read(4096).strip()
    except OSError:
        return None, "unconfigured", ""

    if not raw or not re.fullmatch(r"[A-Za-z0-9._-]{16,256}", raw):
        return None, "invalid", active_key_file
    return raw, "ok", active_key_file


def save_api_key(raw_key: str) -> tuple[bool, str]:
    key = (raw_key or "").strip()
    if not key or not re.fullmatch(r"[A-Za-z0-9._-]{16,256}", key):
        return False, "API key looks invalid (expected 16-256 alphanumeric/dash/underscore characters)."
    os.makedirs(KEY_DIR, mode=0o700, exist_ok=True)
    try:
        os.chmod(KEY_DIR, 0o700)
    except OSError:
        pass
    tmp = f"{KEY_FILE}.tmp.{os.getpid()}.{threading.get_ident()}"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(key + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, KEY_FILE)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return True, "Saved Gemini API key locally (0600)."


def clear_api_key() -> bool:
    removed = False
    for path in (KEY_FILE, _LEGACY_KEY_FILE):
        try:
            os.remove(path)
            removed = True
        except OSError:
            pass
    return removed


def get_gemini_status(mode: str = "auto", model: str = DEFAULT_MODEL) -> dict[str, Any]:
    norm_mode = mode if mode in ("auto", "api", "agy", "cli") else "auto"
    valid_ids = {m["id"] for m in SUPPORTED_MODELS}
    norm_model = model if model in valid_ids else DEFAULT_MODEL
    key, key_status, key_source = read_api_key()
    agy_path = find_agy_cli()
    cli_path = find_gemini_cli()
    agy_ok = bool(agy_path)
    cli_ok = bool(cli_path)
    api_ok = bool(key and key_status == "ok")

    active_backend = "none"
    if norm_mode == "api":
        active_backend = "api" if api_ok else "none"
    elif norm_mode == "agy":
        active_backend = "agy" if agy_ok else "none"
    elif norm_mode == "cli":
        active_backend = "cli" if cli_ok else "none"
    else:
        if api_ok:
            active_backend = "api"
        elif agy_ok:
            active_backend = "agy"
        elif cli_ok:
            active_backend = "cli"

    return {
        "configured": active_backend != "none",
        "activeBackend": active_backend,
        "mode": norm_mode,
        "model": norm_model,
        "apiKeyStatus": key_status,
        "apiKeySource": "environment" if key_source.startswith("env:") else ("local-file" if key_source else ""),
        "keyFilePath": KEY_FILE,
        "agyAvailable": agy_ok,
        "agyPath": agy_path or "",
        "cliAvailable": cli_ok,
        "cliPath": cli_path or "",
        "supportedModels": SUPPORTED_MODELS,
    }


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("Empty response from Gemini.")
    # Strip markdown code fences if present
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except ValueError:
        pass
    # Fallback: extract outermost {...}
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        parsed = json.loads(text[start : end + 1])
        if isinstance(parsed, dict):
            return parsed
    raise ValueError("Could not parse structured JSON from Gemini response.")


def _call_gemini_api(
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    timeout: int = 35,
) -> tuple[str, str]:
    """Call Gemini REST API via stdlib urllib. Returns (raw_text, actual_model)."""
    models_to_try = [model]
    if model != _FALLBACK_MODEL:
        models_to_try.append(_FALLBACK_MODEL)

    last_err = "Gemini API request failed."
    for candidate_model in models_to_try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{candidate_model}:generateContent"
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.15,
                "maxOutputTokens": 2048,
                "responseMimeType": "application/json",
            },
        }
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
                "User-Agent": "bnleez-press/1.0",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                resp_data = json.loads(resp.read(4_000_000).decode("utf-8"))
        except urllib.error.HTTPError as e:
            err_body = ""
            try:
                err_body = e.read(2000).decode("utf-8", errors="ignore")
            except OSError:
                pass
            if e.code in (401, 403):
                raise RuntimeError("Gemini API key was rejected (HTTP 401/403). Check your key in Pillars & Sections.")
            if e.code in (404, 429, 503) and candidate_model != models_to_try[-1]:
                last_err = f"HTTP {e.code} on {candidate_model}"
                continue
            msg = f"Gemini API returned HTTP {e.code}"
            try:
                parsed_err = json.loads(err_body)
                detail = parsed_err.get("error", {}).get("message")
                if detail:
                    msg += f": {detail[:180]}"
            except ValueError:
                pass
            raise RuntimeError(msg)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise RuntimeError(f"Network error contacting Gemini API: {e}")

        candidates = resp_data.get("candidates") or []
        parts_out: list[str] = []
        if candidates:
            for part in (candidates[0].get("content", {}).get("parts") or []):
                if part.get("thought") is True:
                    continue
                if "text" in part:
                    parts_out.append(str(part["text"]))
        text = "\n".join(parts_out).strip()
        if text:
            return text, candidate_model
        last_err = f"Empty response from {candidate_model}"

    raise RuntimeError(last_err)


def _call_agy_cli(
    agy_path: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    timeout: int = 60,
) -> tuple[str, str]:
    """Invoke Antigravity CLI (`agy`) in single-turn JSON print mode using the signed-in Google account."""
    agy_model, effort = _AGY_MODEL_MAP.get(model, ("gemini-4-neon-low", "low"))
    combined = (
        "Do not call any tools, do not read any files, and do not add commentary.\n\n"
        f"{system_prompt}\n\n{user_prompt}\n\n"
        "Respond with ONLY the single valid JSON object and nothing else."
    )
    env = dict(os.environ)
    env["PATH"] = _search_path()
    workdir = os.path.join(HOME, ".cache", "bnleez-press", "agy-tmp")
    os.makedirs(workdir, mode=0o700, exist_ok=True)

    cmd = [
        agy_path,
        "-p", combined,
        "--output-format", "json",
        "--disable-slash-commands",
        "--model", agy_model,
        "--effort", effort,
        "--print-timeout", f"{max(20, timeout - 5)}s",
    ]
    try:
        proc = subprocess.run(
            cmd,
            cwd=workdir,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError("Antigravity CLI (`agy`) timed out waiting for Gemini Pro response.")
    except OSError as e:
        raise RuntimeError(f"Could not launch Antigravity CLI (`agy`): {e}")

    out = (proc.stdout or "").strip()
    if proc.returncode != 0:
        err = (proc.stderr or out or "").strip()
        if "login" in err.lower() or "auth" in err.lower():
            raise RuntimeError("Antigravity CLI is not signed in. Run `agy login` in a terminal.")
        raise RuntimeError(f"Antigravity CLI exited {proc.returncode}: {err[:220]}")

    if not out:
        raise RuntimeError("Antigravity CLI returned empty output.")

    # Parse JSON envelope printed on the last line (ignoring any startup info lines)
    for line in reversed(out.splitlines()):
        s = line.strip()
        if not s.startswith("{"):
            continue
        try:
            env_json = json.loads(s)
            if isinstance(env_json, dict) and isinstance(env_json.get("response"), str):
                if env_json.get("status") and env_json.get("status") != "SUCCESS":
                    raise RuntimeError(f"Antigravity CLI returned status {env_json.get('status')}")
                return env_json["response"], agy_model
        except ValueError:
            continue

    return out, agy_model


def _call_gemini_cli(
    cli_path: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    timeout: int = 60,
) -> tuple[str, str]:
    """Invoke local Gemini CLI (OAuth / Gemini Pro subscription). Returns (raw_text, model)."""
    combined = f"{system_prompt}\n\n{user_prompt}\n\nRespond with ONLY valid JSON and nothing else."
    env = dict(os.environ)
    env["PATH"] = _search_path()

    cmds = [
        [cli_path, "-m", model, "-p", combined, "--output-format", "json"],
        [cli_path, "-m", model, "-p", combined],
    ]
    last_err = "Gemini CLI failed."
    for cmd in cmds:
        try:
            proc = subprocess.run(
                cmd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError("Gemini CLI timed out waiting for response.")
        except OSError as e:
            raise RuntimeError(f"Could not launch Gemini CLI: {e}")

        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            if "--output-format" in cmd and ("unknown" in err.lower() or "option" in err.lower()):
                continue
            if "auth" in err.lower() or "login" in err.lower():
                raise RuntimeError("Gemini CLI is not signed in. Run `gemini` in a terminal to sign in with your Google / Gemini Pro account.")
            last_err = f"Gemini CLI exited {proc.returncode}: {err[:220]}"
            continue

        out = (proc.stdout or "").strip()
        if not out:
            last_err = "Gemini CLI returned empty output."
            continue
        # Unwrap `--output-format json` envelope if present
        try:
            env_json = json.loads(out)
            if isinstance(env_json, dict) and isinstance(env_json.get("response"), str):
                return env_json["response"], model
        except ValueError:
            pass
        return out, model

    raise RuntimeError(last_err)


def _invoke_gemini(
    *,
    mode: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
) -> tuple[str, str, str]:
    """Dispatch to configured Gemini backend. Returns (raw_text, backend, actual_model)."""
    status = get_gemini_status(mode=mode, model=model)
    backend = status["activeBackend"]
    norm_model = status["model"]

    if backend == "api":
        key, _, _ = read_api_key()
        assert key is not None
        text, actual = _call_gemini_api(key, norm_model, system_prompt, user_prompt)
        return text, "api", actual
    if backend == "agy":
        agy_path = status["agyPath"]
        text, actual = _call_agy_cli(agy_path, norm_model, system_prompt, user_prompt)
        return text, "agy", actual
    if backend == "cli":
        cli_path = status["cliPath"]
        text, actual = _call_gemini_cli(cli_path, norm_model, system_prompt, user_prompt)
        return text, "cli", actual

    raise RuntimeError(
        "Gemini Pro is not configured yet. Open Pillars & Sections → Gemini Pro Integration "
        "to connect via Antigravity CLI (`agy`) or a Google AI Studio API key."
    )


def test_gemini_connection(mode: str = "auto", model: str = DEFAULT_MODEL) -> dict[str, Any]:
    t0 = time.time()
    try:
        raw, backend, actual_model = _invoke_gemini(
            mode=mode,
            model=model,
            system_prompt='You are a connectivity probe. Reply only with JSON: {"status":"ok"}',
            user_prompt='Return {"status":"ok"}.',
        )
        _extract_json_object(raw)
        label = {"api": "Gemini API", "agy": "Antigravity CLI (agy)", "cli": "Gemini CLI"}.get(backend, backend)
        return {
            "ok": True,
            "backend": backend,
            "model": actual_model,
            "latencyMs": int((time.time() - t0) * 1000),
            "message": f"Connected via {label} ({actual_model}).",
        }
    except Exception as e:
        return {
            "ok": False,
            "backend": get_gemini_status(mode=mode, model=model)["activeBackend"],
            "model": model,
            "latencyMs": int((time.time() - t0) * 1000),
            "error": str(e),
        }


def tailor_filters(
    *,
    scope: str,
    query: str,
    taxonomy: dict[str, Any],
    items: list[dict[str, Any]],
    mode: str = "auto",
    model: str = DEFAULT_MODEL,
) -> dict[str, Any]:
    """Use Gemini Pro to translate a natural-language query into structured filters + semantic matches."""
    clean_scope = scope if scope in ("pipeline", "brain", "published") else "pipeline"
    clean_query = (query or "").strip()
    if not clean_query:
        raise ValueError("Please enter a search or filter request for Gemini Pro.")

    pillars = [str(p.get("name") or "") for p in (taxonomy.get("pillars") or []) if p.get("name")]
    sections = [str(s.get("name") or "") for s in (taxonomy.get("sections") or []) if s.get("name")]
    formats = [str(f) for f in (taxonomy.get("formats") or ["article", "x-article", "note", "podcast", "video", "live"])]
    locations = [str(loc) for loc in (taxonomy.get("locations") or ["substack", "x", "non-substack"])]
    workflows = [str(w) for w in (taxonomy.get("workflows") or ["write-first", "substack-first", "cross-post"])]
    ndaa_stages = [str(n) for n in (taxonomy.get("ndaaStages") or ["Notice", "Decide", "Assess", "Adapt"])]
    stages = [str(st) for st in (taxonomy.get("stages") or ["idea", "outline", "drafting", "ready", "scheduled", "published", "completed"])]
    sources = sorted({str(it.get("sourceBucket") or "") for it in items if it.get("sourceBucket")})
    queue_groups = sorted({str(it.get("queueGroup") or "") for it in items if it.get("queueGroup")})

    # Compact catalog snapshot (capped at 120 items, strictly non-restricted metadata)
    compact_items: list[dict[str, Any]] = []
    valid_ids: set[str] = set()
    for it in items[:120]:
        iid = str(it.get("id") or "").strip()
        if not iid:
            continue
        valid_ids.add(iid)
        if clean_scope == "pipeline":
            compact_items.append({
                "id": iid,
                "title": str(it.get("title") or "")[:120],
                "subtitle": str(it.get("subtitle") or "")[:120],
                "stage": it.get("stage") or "",
                "location": it.get("location") or "substack",
                "workflow": it.get("workflow") or "",
                "format": it.get("format") or "",
                "pillar": it.get("pillar") or "",
                "section": it.get("section") or "",
                "ndaa": it.get("ndaa") or "",
                "queueGroup": it.get("queueGroup") or "",
                "wordCount": int(it.get("wordCount") or 0),
                "targetDate": it.get("targetDate") or "",
                "publishedDate": it.get("publishedDate") or "",
                "completedDate": it.get("completedDate") or "",
                "completedDestination": it.get("completedDestination") or "",
                "hasVaultDraft": bool(it.get("vaultPath")),
                "notes": str(it.get("notes") or "")[:140],
            })
        elif clean_scope == "brain":
            compact_items.append({
                "id": iid,
                "title": str(it.get("title") or "")[:120],
                "sourceBucket": it.get("sourceBucket") or "",
                "format": it.get("suggestedFormat") or "",
                "location": it.get("suggestedLocation") or "substack",
                "destinations": it.get("destinations") or [],
                "pillar": it.get("suggestedPillar") or "",
                "section": it.get("suggestedSection") or "",
                "ndaa": it.get("suggestedNdaa") or "",
                "wordCount": int(it.get("wordCount") or 0),
                "tags": (it.get("tags") or [])[:6],
                "excerpt": str(it.get("excerpt") or "")[:140],
            })
        else:  # published
            shares = it.get("shares") or {}
            compact_items.append({
                "id": iid,
                "title": str(it.get("title") or "")[:120],
                "subtitle": str(it.get("subtitle") or "")[:120],
                "date": it.get("date") or "",
                "channel": it.get("channel") or "substack",
                "format": it.get("format") or "",
                "pillar": it.get("pillar") or "",
                "section": it.get("section") or "",
                "ndaa": it.get("ndaa") or "",
                "sharedLinkedIn": bool(shares.get("linkedin")),
                "sharedX": bool(shares.get("x")),
            })

    system_prompt = (
        "You are the Gemini Pro editorial filter engine inside bnleez Press, a local "
        "Substack, X Articles, and Markdown knowledge-base publication manager.\n"
        "Your job is to convert the user's natural-language request into:\n"
        "1. Exact structured filters using ONLY the allowed values provided.\n"
        "2. Optional semantic item selection (matchedIds ordered best-first) + crisp 4-10 word per-item reasons "
        "when the request involves topic, theme, audience, angle, or semantic nuance beyond exact dropdown filters.\n\n"
        "Return ONLY a single valid JSON object with this exact shape:\n"
        "{\n"
        '  "summary": "1 concise sentence explaining the tailored filter",\n'
        '  "suggestedPresetName": "2-4 word preset label",\n'
        '  "filters": {\n'
        '    "search": "",\n'
        '    "pillar": "",\n'
        '    "section": "",\n'
        '    "format": "",\n'
        '    "location": "",\n'
        '    "channel": "",\n'
        '    "workflow": "",\n'
        '    "ndaa": "",\n'
        '    "stage": "",\n'
        '    "source": "",\n'
        '    "queueGroup": "",\n'
        '    "minWords": null,\n'
        '    "maxWords": null,\n'
        '    "scheduled": "",\n'
        '    "published": "",\n'
        '    "unsharedOn": "",\n'
        '    "hasVaultDraft": null\n'
        "  },\n"
        '  "useSemanticIds": true,\n'
        '  "matchedIds": ["id1", "id2"],\n'
        '  "reasons": {"id1": "Short reason why this matches"}\n'
        "}\n\n"
        "Rules:\n"
        "- Leave any unused filter as \"\" or null. Never invent values outside the allowed lists.\n"
        "- `location` (pipeline and brain scopes) must be \"\", \"substack\", \"x\" (X Articles), or \"non-substack\" (Permanent Notes; pipeline only).\n"
        "- `channel` (published scope only) must be \"\", \"substack\", or \"x\".\n"
        "- `workflow` (pipeline scope only) must be \"\", \"write-first\", \"substack-first\", or \"cross-post\".\n"
        "- `scheduled` must be \"\", \"scheduled\" (has targetDate or stage=scheduled), or \"unscheduled\" (no targetDate and stage!=scheduled).\n"
        "- `published` must be \"\", \"published\", or \"unpublished\".\n"
        "- `stage: \"completed\"` represents Markdown files marked done/completed off-platform (not published to Substack or X), often with a `completedDestination` such as Shared Directly, Classroom, Website, or Internal Reference.\n"
        "- `unsharedOn` (published scope only) must be \"\", \"linkedin\", \"x\", or \"any\" (missing either LinkedIn or X).\n"
        "- Set `search` to \"\" when `useSemanticIds` is true so substring search doesn't accidentally hide semantic matches.\n"
        "- If the query is purely structural (e.g. 'all X articles in Field Notes' or 'all podcasts in Core Essays'), set `useSemanticIds` to false and `matchedIds` to [].\n"
        "- If the query asks for a topic, audience, angle, or recommendation (e.g. 'best workflow guides for independent writers' or 'quick notes about creative judgment'), set `useSemanticIds` to true, include every relevant item ID from the catalog in `matchedIds` (ranked best-first), and give each one a brief `reasons` entry."
    )

    user_prompt = json.dumps(
        {
            "scope": clean_scope,
            "userQuery": clean_query,
            "allowedValues": {
                "pillars": pillars,
                "sections": sections,
                "formats": formats,
                "locations": locations if clean_scope == "pipeline" else (["substack", "x"] if clean_scope == "brain" else []),
                "channels": ["substack", "x"] if clean_scope == "published" else [],
                "workflows": workflows if clean_scope == "pipeline" else [],
                "ndaaStages": ndaa_stages,
                "stages": stages if clean_scope == "pipeline" else [],
                "sources": sources if clean_scope == "brain" else [],
                "queueGroups": queue_groups if clean_scope == "pipeline" else [],
            },
            "catalog": compact_items,
        },
        ensure_ascii=False,
    )

    raw_text, backend, actual_model = _invoke_gemini(
        mode=mode,
        model=model,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
    )
    parsed = _extract_json_object(raw_text)

    # Sanitize structured filters against allowed taxonomy values
    raw_f = parsed.get("filters") if isinstance(parsed.get("filters"), dict) else {}

    def pick(val: Any, allowed: list[str]) -> str:
        s = str(val or "").strip()
        if not s:
            return ""
        if s in allowed:
            return s
        low = s.lower()
        for a in allowed:
            if a.lower() == low:
                return a
        return ""

    def opt_int(val: Any) -> int | None:
        if val is None or val == "" or isinstance(val, bool):
            return None
        try:
            n = int(val)
            return n if n >= 0 else None
        except (ValueError, TypeError):
            return None

    def opt_bool(val: Any) -> bool | None:
        if isinstance(val, bool):
            return val
        return None

    use_sem = bool(parsed.get("useSemanticIds", False))
    raw_ids = parsed.get("matchedIds") if isinstance(parsed.get("matchedIds"), list) else []
    matched_ids = [str(i) for i in raw_ids if str(i) in valid_ids]
    # Deduplicate preserving rank order
    dedup_ids: list[str] = []
    seen_ids: set[str] = set()
    for mid in matched_ids:
        if mid not in seen_ids:
            seen_ids.add(mid)
            dedup_ids.append(mid)

    raw_reasons = parsed.get("reasons") if isinstance(parsed.get("reasons"), dict) else {}
    reasons = {
        str(k): str(v).strip()[:120]
        for k, v in raw_reasons.items()
        if str(k) in seen_ids and str(v or "").strip()
    }

    clean_filters = {
        "search": "" if (use_sem and dedup_ids) else str(raw_f.get("search") or "").strip()[:120],
        "pillar": pick(raw_f.get("pillar"), pillars),
        "section": pick(raw_f.get("section"), sections),
        "format": pick(raw_f.get("format"), formats),
        "location": pick(raw_f.get("location"), locations if clean_scope == "pipeline" else ["substack", "x"]) if clean_scope in ("pipeline", "brain") else "",
        "channel": pick(raw_f.get("channel"), ["substack", "x"]) if clean_scope == "published" else "",
        "workflow": pick(raw_f.get("workflow"), workflows) if clean_scope == "pipeline" else "",
        "ndaa": pick(raw_f.get("ndaa"), ndaa_stages),
        "stage": pick(raw_f.get("stage"), stages) if clean_scope == "pipeline" else "",
        "source": pick(raw_f.get("source"), sources) if clean_scope == "brain" else "",
        "queueGroup": pick(raw_f.get("queueGroup"), queue_groups) if clean_scope == "pipeline" else "",
        "minWords": opt_int(raw_f.get("minWords")),
        "maxWords": opt_int(raw_f.get("maxWords")),
        "scheduled": pick(raw_f.get("scheduled"), ["scheduled", "unscheduled"]) if clean_scope == "pipeline" else "",
        "published": pick(raw_f.get("published"), ["published", "unpublished"]) if clean_scope == "pipeline" else "",
        "unsharedOn": pick(raw_f.get("unsharedOn"), ["linkedin", "x", "any"]) if clean_scope == "published" else "",
        "hasVaultDraft": opt_bool(raw_f.get("hasVaultDraft")) if clean_scope == "pipeline" else None,
    }

    summary = str(parsed.get("summary") or "").strip()[:220] or f'Tailored {clean_scope} filters for "{clean_query}"'
    preset_name = str(parsed.get("suggestedPresetName") or "").strip()[:48] or clean_query[:36]

    return {
        "ok": True,
        "backend": backend,
        "model": actual_model,
        "scope": clean_scope,
        "query": clean_query,
        "summary": summary,
        "suggestedPresetName": preset_name,
        "filters": clean_filters,
        "useSemanticIds": bool(use_sem and (dedup_ids or not any(clean_filters.values()))),
        "matchedIds": dedup_ids,
        "reasons": reasons,
    }
