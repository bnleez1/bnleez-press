# Substack Studio

A lightweight, local-first publication manager and Markdown vault bridge for Substack (zero external Python dependencies).

> **Disclaimer:** Substack Studio is an **independent, unofficial open-source project**. It is **not** affiliated with, endorsed by, or sponsored by Substack Inc. "Substack" is a trademark of Substack Inc.

![Substack Studio — Weekly Cadence Calendar, Active Queue, and Gemini Pro Filter Bar](docs/substack-studio.png)

> **Full Documentation:** See **[USER_MANUAL.md](USER_MANUAL.md)** for a complete walkthrough of all 4 tabs, workflows, live auto-reconciliation, Gemini Pro filter tailoring, YAML frontmatter syncing, keyboard shortcuts, and the local HTTP API. See **[SECURITY.md](SECURITY.md)** for the security model and vulnerability reporting.

## Features

- **Weekly Cadence Calendar, 3-State Queue, and 6-Stage Kanban:** Manage articles, Substack Notes, podcasts, videos, and live broadcasts from Idea → Outline → Drafting → Ready → Scheduled → Published.
- **Anchor Pack Spin-Off Tracking:** Track companion Notes, Podcast episodes, Videos, and social syndication directly on each card.
- **Markdown Vault Integration:** Discovers drafts in `03_Outputs/Substack/` (including staged `Queue/` folders), copy-compiles ideas from `02_Creation/`, back-syncs YAML frontmatter, and provides Zero-Deletion **Archive / Retire** support.
- **Read-Only Live Substack Sync & 1-Click Composer Handoff:** Cursor-paginates your publication's public `/api/v1/posts` and `/api/v1/notes` endpoints, auto-detects newly published drafts (by URL, title, first Markdown heading, subtitle, or slug), records live publish dates, and provides a **1-click Copy & Open in Substack ↗** handoff (strips YAML frontmatter, copies clean body text to clipboard, and opens Substack's native composer/scheduler—staying strictly read-only toward Substack).
- **Gemini Pro Search & Filter Tailoring:** Translate natural-language prompts into structured dropdown filters, advanced filter chips, semantic rankings, and reusable presets—via Google AI Studio API key (`~/.config/substack-studio/gemini-key`, `0600`), Antigravity CLI (`agy`), or Gemini CLI (`gemini`).

## Quick Start

Requires Python 3.10+ (tested primarily on **Linux**; basic macOS opener support included). No third-party packages needed.

```bash
export SUBSTACK_STUDIO_VAULT="/path/to/your/markdown-vault"
export SUBSTACK_STUDIO_PUBLICATION_URL="https://yourpublication.substack.com"
python3 server.py
```

Open `http://127.0.0.1:47821` in your browser.

## Configuration

| Environment Variable | Default | Purpose |
| :--- | :--- | :--- |
| `SUBSTACK_STUDIO_PORT` | `47821` | Local HTTP port (`127.0.0.1` only) |
| `SUBSTACK_STUDIO_VAULT` | `~/Write` (auto-detected) | Path to your Markdown vault |
| `SUBSTACK_STUDIO_DRIVE` | Parent drive root | Optional external directory root for portable `drive:` paths |
| `SUBSTACK_STUDIO_PUBLICATION_URL` | `publication-manager.json` | Your Substack publication base URL |
| `SUBSTACK_STUDIO_EXTRA_DIRS` | *(empty)* | Optional colon-separated extra folders to scan for ideas |
| `SUBSTACK_STUDIO_TOPICS` | *(empty)* | Optional JSON file of curated seed topics |
| `SUBSTACK_STUDIO_COOKIE` | `~/.config/substack-studio/substack-cookie` | Optional `0600` file holding `connect.sid` to mirror live Substack drafts |
| `SUBSTACK_STUDIO_EDITOR` | `omawrite` / `xdg-open` | Preferred local Markdown editor |
| `GEMINI_API_KEY` | `~/.config/substack-studio/gemini-key` | Optional Google AI Studio key for Gemini Pro filter tailoring |

All publication state (pillars, sections, pipeline cards, custom filter presets) is stored atomically in `<VAULT>/99_System/Publishing/publication-manager.json`. Secrets (optional Substack cookie and Gemini API key) stay strictly local in `~/.config/substack-studio/` (`0600`) and are never written into the vault or synced.

## Privacy, Ethics & Platform Notice

- **Read-Only & Personal Publication Scope:** Substack Studio is designed strictly as a read-only personal workflow tool for your *own* publication. It never auto-posts, edits Substack content, scrapes other creators' paywalled posts, or automates likes/comments/follows.
- **Unofficial Endpoints & Optional `connect.sid` Warning:** Live sync reads Substack's undocumented public JSON endpoints (`/api/v1/posts`, `/api/v1/notes`), which may change without notice. The optional live-drafts feature uses a local `connect.sid` session cookie—a **full-access account credential** that must never be shared, synced, or committed, and whose automated use may conflict with Substack's Terms of Use. Leave `SUBSTACK_STUDIO_COOKIE` unconfigured if you prefer public-only sync.
- **Optional Gemini Data Disclosure:** Using the Gemini Pro filter bar transmits compact non-restricted catalog metadata (titles, tags, pillars, word counts, and short excerpts/working notes up to 140 chars—including unpublished draft titles) to Google's Gemini API or your configured CLI (`agy` / `gemini`). Restricted folders and private notes are blocked by the privacy firewall.

## License

MIT
