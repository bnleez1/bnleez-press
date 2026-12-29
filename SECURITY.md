# Security & Privacy Policy — bnleez Press™

## Security Model

**bnleez Press™** is designed as a **single-user, local-first application**:

- **Loopback-Only Server:** `server.py` binds exclusively to `127.0.0.1` (never `0.0.0.0`) and validates the `Host` header (`127.0.0.1` / `localhost` only) to block DNS rebinding.
- **CSRF & Clickjacking Protections:** State-changing `POST` endpoints reject cross-origin `Origin`, `Referer`, and `Sec-Fetch-Site` headers and require `Content-Type: application/json`. All responses set `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, and a strict `Content-Security-Policy`.
- **Vault Boundary & Privacy Firewall:** Both `brain_scanner.py` and the HTTP server (`/api/note` and `/api/open`) resolve symlinks and path traversals (`os.path.realpath`) before checking boundaries. Files outside the configured vault (or explicitly configured `BNLEEZ_PRESS_DRIVE`), hidden paths (`.`-prefixed), and sensitive folders (`Restricted`, `Personal_Records`, `People`, `Journal`, `Grades`, `Roster`, `Rosters`, `04_Archive`, `99_System`, `.obsidian`, `.trash`, `.git`) are blocked. Local file opening via `/api/open` is restricted to plain-text note extensions (`.md`, `.markdown`, `.txt`).
- **Secret Isolation:** Optional credentials (`~/.config/bnleez-press/gemini-key` and `~/.config/bnleez-press/substack-cookie`) are stored strictly outside the vault with `0600` permissions. Both readers refuse group- or world-readable files (`insecure`). Cookies are never sent over non-`https://` URLs, and Gemini API keys are sent only via the `x-goog-api-key` header.
- **Zero-Deletion Design:** bnleez Press never deletes vault notes; retiring a draft moves it non-destructively to `04_Archive/Retired_Substack_Drafts/`.

## Important User Warnings

1. **Optional `connect.sid` Cookie:** Copying your Substack `connect.sid` session cookie grants **full account access** (publishing, subscriber data, and account settings). Treat `~/.config/bnleez-press/substack-cookie` like a password—never commit, share, or sync it to cloud storage. Using session cookies in third-party scripts may also conflict with Substack's Terms of Use. This feature is completely optional.
2. **Optional Gemini Pro Filter Tailoring:** When you run a query in the Gemini Pro bar, compact non-restricted catalog metadata (item titles, subtitles, pillars, tags, word counts, and short excerpts/notes up to 140 characters—including unpublished draft titles/notes) is sent to Google's Gemini API or your configured CLI (`agy` / `gemini`). Do not enable Gemini filtering if you do not want draft metadata sent to Google.

## Reporting a Vulnerability

If you discover a security or privacy vulnerability in **bnleez Press™**:

1. **Do not** open a public GitHub issue with exploit details.
2. Use GitHub's **Private Vulnerability Reporting** ("Report a vulnerability" under the repository's **Security** tab), or contact the maintainer privately via their GitHub profile (`@bnleez1`).
3. Include a clear description of the issue, reproduction steps, and potential impact. We will acknowledge reports promptly and coordinate a fix before public disclosure.
