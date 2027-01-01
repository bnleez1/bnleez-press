# bnleez Press™

A lightweight, local-first publication manager, editorial calendar, and Markdown vault bridge for Substack and X Articles (zero external Python dependencies).

> **Affiliation & Trademark Notice:** **bnleez Press™** is an **independent, unofficial open-source project** by Benjamin L. Stewart. It is **not** affiliated with, endorsed by, or sponsored by Substack Inc. or X Corp. "Substack" is a trademark of Substack Inc.; "X" is a trademark of X Corp. See **[TRADEMARK.md](TRADEMARK.md)** for brand usage guidelines.

![bnleez Press — Weekly Cadence Calendar, Active Queue, and Gemini Pro Filter Bar](docs/bnleez-press.png)

> **Full Documentation:** See **[USER_MANUAL.md](USER_MANUAL.md)** for a complete walkthrough of all 4 tabs, workflows, live auto-reconciliation, 1-click composer handoff, Gemini Pro filter tailoring, YAML frontmatter syncing, keyboard shortcuts, and the local HTTP API. See **[SECURITY.md](SECURITY.md)** for the security model and vulnerability reporting.

## Features

- **Weekly Cadence Calendar, 3-State Queue, and 6-Stage Kanban:** Manage Substack articles, X Articles, Substack Notes, podcasts, videos, live broadcasts, and Permanent Notes from Idea → Outline → Drafting → Ready → Scheduled → Published / Completed.
- **Anchor Pack Spin-Off & Cross-Post Tracking:** Track companion Notes, X Articles, Podcast episodes, Videos, and social syndication directly on each card, with 1-click **Adapt to X Article** copy-compilation from Substack essays into `03_Outputs/X/Queue/`.
- **Markdown Vault Integration:** Discovers drafts in `03_Outputs/Substack/` and `03_Outputs/X/` (including staged `Queue/` folders), merges `03_Outputs/X/Published/` into Published & Analytics, copy-compiles ideas from `02_Creation/` (honoring `destinations: [substack, x]` and `x_status`), back-syncs YAML frontmatter (`substack_*` and `x_*`), and provides Zero-Deletion **Archive / Retire** support.
- **Read-Only Live Substack Sync & 1-Click Rich-HTML Composer Handoff:** Cursor-paginates your Substack publication's public `/api/v1/posts` and `/api/v1/notes` endpoints, auto-detects newly published Substack drafts, and provides 1-click **Copy Rich Article & Open Substack ↗** and **Copy Rich X Article & Open X ↗** handoffs (strips YAML frontmatter and HTML comments, cleans Obsidian wikilinks/callouts, splits out `## Companion X Promo Post` into its own 1-click X post handoff, and converts Markdown tables to clean bullet lists for X Articles—staying strictly read-only with zero scraping or X cookies).
- **Gemini Pro Search & Filter Tailoring:** Translate natural-language prompts into structured dropdown filters, advanced filter chips, semantic rankings, and reusable presets—via Google AI Studio API key (`~/.config/bnleez-press/gemini-key`, `0600`), Antigravity CLI (`agy`), or Gemini CLI (`gemini`).

## Quick Start

Requires Python 3.10+ (tested primarily on **Linux**; basic macOS opener support included). No third-party packages needed.

```bash
git clone https://github.com/bnleez1/bnleez-press.git
cd bnleez-press

export BNLEEZ_PRESS_VAULT="/path/to/your/markdown-vault"
export BNLEEZ_PRESS_PUBLICATION_URL="https://yourpublication.substack.com"
python3 server.py
```

Open `http://127.0.0.1:47821` in your browser.

## Configuration

| Environment Variable | Default | Purpose |
| :--- | :--- | :--- |
| `BNLEEZ_PRESS_PORT` | `47821` | Local HTTP port (`127.0.0.1` only) |
| `BNLEEZ_PRESS_VAULT` | `~/Write` (auto-detected) | Path to your Markdown vault |
| `BNLEEZ_PRESS_DRIVE` | *(empty)* | Optional external directory root for portable `drive:` paths |
| `BNLEEZ_PRESS_PUBLICATION_URL` | `publication-manager.json` | Your Substack publication base URL |
| `BNLEEZ_PRESS_X_URL` | *(empty)* | Optional X profile URL (e.g. `https://x.com/yourhandle`) for the Publish quick menu |
| `BNLEEZ_PRESS_EXTRA_DIRS` | *(empty)* | Optional colon-separated extra folders to scan for ideas |
| `BNLEEZ_PRESS_TOPICS` | *(empty)* | Optional JSON file of curated seed topics |
| `BNLEEZ_PRESS_COOKIE` | `~/.config/bnleez-press/substack-cookie` | Optional `0600` file holding `connect.sid` to mirror live Substack drafts |
| `BNLEEZ_PRESS_EDITOR` | `omawrite` / `xdg-open` | Preferred local Markdown editor |
| `BNLEEZ_PRESS_EDITOR_WIDTH_RATIO` | `0.672` | Side-by-side width share for the Markdown editor on MangoWM (`0.35`–`0.85`, or `0` to disable) |
| `GEMINI_API_KEY` | `~/.config/bnleez-press/gemini-key` | Optional Google AI Studio key for Gemini Pro filter tailoring |

*(Legacy `SUBSTACK_STUDIO_*` environment variables and `~/.config/substack-studio/` paths remain supported as fallbacks.)*

All publication state (pillars, sections, pipeline cards, custom filter presets) is stored atomically in `<VAULT>/99_System/Publishing/publication-manager.json`. Secrets (optional Substack cookie and Gemini API key) stay strictly local in `~/.config/bnleez-press/` (`0600`) and are never written into the vault or synced.

## Privacy, Ethics & Platform Notice

- **Read-Only & Personal Publication Scope:** bnleez Press is designed strictly as a read-only personal workflow tool for your *own* publication. It never auto-posts, edits Substack content, scrapes other creators' paywalled posts, or automates likes/comments/follows.
- **Unofficial Endpoints & Optional `connect.sid` Warning:** Live sync reads Substack's undocumented public JSON endpoints (`/api/v1/posts`, `/api/v1/notes`), which may change without notice. The optional live-drafts feature uses a local `connect.sid` session cookie—a **full-access account credential** that must never be shared, synced, or committed, and whose automated use may conflict with Substack's Terms of Use. Leave `BNLEEZ_PRESS_COOKIE` unconfigured if you prefer public-only sync.
- **Optional Gemini Data Disclosure:** Using the Gemini Pro filter bar transmits compact non-restricted catalog metadata (titles, tags, pillars, word counts, and short excerpts/working notes up to 140 chars—including unpublished draft titles) to Google's Gemini API or your configured CLI (`agy` / `gemini`). Restricted folders and private notes are blocked by the privacy firewall.

## License & Trademark

- **Code & Documentation:** Licensed under the [MIT License](LICENSE) — Copyright (c) 2026 Benjamin L. Stewart.
- **Trademark:** **bnleez Press™** and **`bnleez-press`** are trademarks claimed by Benjamin L. Stewart. The MIT License does not grant permission to redistribute modified forks under the **bnleez Press™** name; see **[TRADEMARK.md](TRADEMARK.md)**.
