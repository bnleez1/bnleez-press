# bnleez Press™ — User Manual

> A local-first publication manager, editorial calendar, Markdown vault bridge, and Gemini Pro filter engine for Substack and X Articles — built with Python's standard library and vanilla HTML/CSS/JS (zero external dependencies).
>
> **Affiliation & Trademark Notice:** **bnleez Press™** is an **independent, unofficial open-source project** by Benjamin L. Stewart and is **not** affiliated with, endorsed by, or sponsored by Substack Inc. or X Corp. "Substack" is a trademark of Substack Inc.; "X" is a trademark of X Corp. See [TRADEMARK.md](TRADEMARK.md) for brand guidelines.

![bnleez Press — Weekly Cadence Calendar, Active Queue, and Gemini Pro Filter Bar](docs/bnleez-press.png)

---

## Table of Contents

1. [Overview & Design Philosophy](#1-overview--design-philosophy)
2. [Installation & Running](#2-installation--running)
3. [Vault Folder Structure & Content Lifecycle](#3-vault-folder-structure--content-lifecycle)
4. [Interface Walkthrough](#4-interface-walkthrough)
   - [Top Command Bar & KPI Ribbon](#top-command-bar--kpi-ribbon)
   - [Tab 1: Studio (Calendar, Queue & Kanban)](#tab-1-studio-calendar-queue--kanban)
   - [Tab 2: Open Brain Ideas](#tab-2-open-brain-ideas)
   - [Tab 3: Published & Analytics](#tab-3-published--analytics)
   - [Tab 4: Pillars & Sections](#tab-4-pillars--sections)
5. [The Item Inspector Drawer](#5-the-item-inspector-drawer)
6. [Live Substack Sync & Auto-Reconciliation](#6-live-substack-sync--auto-reconciliation)
7. [Gemini Pro Search Filters & Reusable Presets](#7-gemini-pro-search-filters--reusable-presets)
8. [YAML Frontmatter & Two-Way Vault Sync](#8-yaml-frontmatter--two-way-vault-sync)
9. [Configuration, Environment Variables & Data Files](#9-configuration-environment-variables--data-files)
10. [Keyboard Shortcuts](#10-keyboard-shortcuts)
11. [Local HTTP API Reference](#11-local-http-api-reference)
12. [Privacy, Security & Troubleshooting](#12-privacy-security--troubleshooting)

---

## 1. Overview & Design Philosophy

bnleez Press bridges a local Markdown knowledge vault (such as Obsidian or Write) with a live Substack publication:

- **Local-First & Zero Dependencies:** Runs on `127.0.0.1:47821` using Python 3.10+ standard library only—no database server, no Node build step, no `pip install`.
- **Sovereign Markdown Source of Truth:** Drafts remain plain-text `.md` files with YAML frontmatter in your vault. Portable vault-relative paths keep state synchronized cleanly across multiple machines.
- **Read-Only Toward Substack:** bnleez Press never publishes, edits, or posts to Substack on your behalf. It reads your public publication feed (and optionally your live drafts via a local session cookie) and opens Substack's web editor in your default browser when you're ready to compose or ship.
- **Zero-Deletion Safety:** bnleez Press **never deletes** any Markdown note in your vault. Retiring a draft marks `status: archived`, moves it non-destructively to `04_Archive/Retired_Substack_Drafts/`, and appends an audit entry to `00_Context/change-log.md`.

---

## 2. Installation & Running

### Quick Start

```bash
git clone https://github.com/bnleez1/bnleez-press.git
cd bnleez-press

export BNLEEZ_PRESS_VAULT="/path/to/your/vault"
export BNLEEZ_PRESS_PUBLICATION_URL="https://yourpublication.substack.com"
python3 server.py
```

Open **`http://127.0.0.1:47821`** in any modern browser.

### Optional: Running as a Linux `systemd --user` Service

Create `~/.config/systemd/user/bnleez-press.service`:

```ini
[Unit]
Description=bnleez Press local publication manager server
After=network-online.target

[Service]
Type=simple
WorkingDirectory=%h/Work/bnleez-press
ExecStart=/usr/bin/python3 -u %h/Work/bnleez-press/server.py
Restart=on-failure
RestartSec=3
Environment=BNLEEZ_PRESS_PORT=47821
Environment="BNLEEZ_PRESS_VAULT=%h/Write"
Environment="BNLEEZ_PRESS_PUBLICATION_URL=https://yourpublication.substack.com"

[Install]
WantedBy=default.target
```

Enable and start the service:

```bash
systemctl --user daemon-reload
systemctl --user enable --now bnleez-press.service
systemctl --user status bnleez-press.service
```

---

## 3. Vault Folder Structure & Content Lifecycle

bnleez Press expects (and automatically creates as needed) a clean folder progression inside your vault:

```text
02_Creation/Concepts_&_Themes/Pages/   ──▶ Evergreen source notes (wiki / concept hub)
              │
              ▼  ("Create Draft .md" in Open Brain Ideas — copy-and-compile)
03_Outputs/Substack/Queue/             ──▶ Staged outlines & series queues
  ├── Standalone/                          • Independent one-off essay drafts
  └── Series_Name/ (optional series dirs)  • Series-grouped drafts (auto-routed by tag)
              │
              ▼  ("Move to Active Desk →" in Item Inspector Drawer)
03_Outputs/Substack/ (top level)       ──▶ Active Desk (1–3 drafts actively being polished)
              │
              ▼  ("Substack ↗" — paste, format & publish on Substack web editor)
Substack Website (Live Post)           ──▶ Automatically detected on next Sync
              │
              ▼  (Synced archive / Auto-Reconciled)
03_Outputs/Substack/Published/         ──▶ Canonical local copies of published posts
```

### Supporting Vault Paths

| Path | Role |
| :--- | :--- |
| `99_System/Publishing/publication-manager.json` | Canonical tracker state (items, pillars, sections, published tags, Gemini preferences, custom filter presets). Written atomically. |
| `99_System/Publishing/syndication.json` | LinkedIn and X share dates for published posts. |
| `04_Archive/Retired_Substack_Drafts/` | Destination for Substack drafts retired via **Archive / Retire**. Never scanned back into active drafts. |
| `03_Outputs/X/` (`Queue/`, root, `Published/`) | Dedicated X Articles workspace mirroring Substack (`Queue/` for staged outlines/cross-posts, root for Active Desk, `Published/` for canonical published X Articles with `x_url`). |
| `04_Archive/Retired_X_Drafts/` | Destination for X Article drafts retired via **Archive / Retire**. |
| `05_Knowledge_Base/Permanent Notes/` | Standard home for `Permanent Notes` (`location: non-substack`). Switching an item's **Location** to `Permanent Notes` moves its `.md` file here automatically while keeping its Stage tracked in Studio. Excluded from Open Brain Ideas by default (opt-in only via `publish: true`, `substack_status`, or `x_status`). |
| `00_Context/change-log.md` | Append-only audit log updated automatically whenever a draft is archived/retired or moved to Permanent Notes. |

> **Important:** The "Active Desk" is the **top level** of `03_Outputs/Substack/` (files sitting directly inside `03_Outputs/Substack/`, outside `Queue/`, `Published/`, `About/`, and `Archive/`).

---

## 4. Interface Walkthrough

### Top Command Bar & KPI Ribbon

- **Navigation Tabs:**
  - **Studio** — Badge shows active (unpublished) pipeline count.
  - **Open Brain Ideas** — Badge shows available vault suggestions.
  - **Published & Analytics** — Badge shows total synced published posts & notes.
  - **Pillars & Sections** — Editorial taxonomy, Gemini Pro setup, and sync status.
- **`Substack ↗ ▾` Quick Menu:** Direct links to create a new Article, Podcast, Video, or Note, or jump straight to your Substack Drafts, Scheduled, Published, Stats, and Settings pages.
- **`↻ Sync` (Shortcut: `R`):** Forces a fresh vault scan, Substack API sync, and auto-reconciliation pass.
- **`+ New Idea / Draft` (Shortcut: `N`):** Opens the modal to create a new pipeline card (optionally generating a structured Markdown draft in `03_Outputs/Substack/` with YAML frontmatter).
- **KPI Ribbon:** Live counts for **In Pipeline**, **Ready / Scheduled**, **Published (Studio)**, **Cadence** (days since last live Substack post), and **30-Day Pillar Balance** chips.

---

### Tab 1: Studio (Calendar, Queue & Kanban)

Switch layouts anytime using the **`Calendar` | `Queue` | `Kanban`** mode switcher (persisted in `localStorage`).

#### Studio Filter Bar
- **Text search:** Matches title, subtitle, working notes, pillar, and section.
- **Structured dropdowns:** `All Pillars`, `All Sections`, `All Formats` (`article`, `note`, `podcast`, `video`, `live`), and **`All Editorial Lens`** (an optional 4-stage reflective writing lens: `Notice`, `Decide`, `Assess`, `Adapt` — customizable via `lensLabel` and `lenses` in `publication-manager.json`).
- **`✓ Published (N)` Toggle Pill:** Visible in `Calendar` and `Queue` modes (enabled by default). Toggles the **Published on Substack** shelf below your Active Queue so published drafts stay visible for post-publish spin-off tracking instead of disappearing silently.

#### Calendar Mode (Default)
- **5-Week Editorial Grid:** Displays a rolling 5-week window (`This Week`, `Next Week`, `+2 Weeks`…), navigable with `‹ Prev`, `This Week`, and `Next ›`.
- **Drag-and-Drop Scheduling:** Drag any card from the Active Queue onto a week column to assign its target date (defaults to that week's Wednesday). Click `+ Plan Week` in any open week to create a draft pre-targeted for that week.
- **Overdue Strip (`Needs Rescheduling`):** Automatically highlights unpublished drafts whose target date is earlier than this week's Monday, with a 1-click **`This Week`** button to bump them forward.
- **Live Post Cards:** Posts published during any visible week appear directly on the calendar with green **`✓ Published`** / **`✓ Live`** badges.

#### Queue Mode (3-State Active Queue)
Organizes unpublished pipeline work into three focused buckets:
1. **Active Draft** (`drafting` + `ready`) — Includes a soft WIP indicator (`WIP N/2`) when more than 2 drafts are active simultaneously.
2. **Up Next** (`outline` + `idea`) — Queued concepts and outlines waiting to be pulled forward.
3. **Scheduled** (`scheduled`) — Drafts finalized and locked in for publication.

Each queue card provides:
- **Anchor Pack Spin-Off Pills (`Note`, `Podcast`, `Video`, `Syndicated`):** Click any pill to toggle completion directly on the card.
- **Target Publish Date (`mm/dd/yyyy`):** Local planning date that saves immediately to `publication-manager.json` and `target_date:` in YAML frontmatter, places the card on the 5-Week Calendar, and sorts the bucket chronologically. *(Note: This is a local planning date—it does not schedule posts on Substack.com.)*
- **`Write ↗`:** Opens the Markdown draft in your configured editor (`omawrite` or `xdg-open`).
- **`Copy ↗` (1-Click Handoff):** Copies clean draft body text (with YAML frontmatter stripped, or card title/subtitle/notes for card-only items) to your clipboard and opens Substack's native composer so you can paste and use Substack's own scheduler—keeping bnleez Press strictly read-only.
- **`Substack ↗`:** Opens the linked Substack URL, or opens the Substack composer for that format if unlinked.
- **Quick Stage Advance:**
  - In *Up Next*: **`Start →`** moves to `drafting`.
  - In *Active Draft*: **`Schedule →`** moves to `scheduled` (does not schedule on Substack.com; use after scheduling in Substack's editor).
  - In *Scheduled*: **`Ship ✓`** moves to `published`.

#### Published on Substack Shelf
Shown below the Active Queue whenever **`✓ Published`** is toggled on:
- Lists all tracked vault drafts confirmed published, sorted newest-first by `publishedDate`.
- Displays an emerald **`✓ Published · <date>`** badge, **`Write ↗`**, **`Live Post ↗`**, and interactive **Anchor Pack Spin-Off Pills** so you can continue checking off companion Notes, Podcasts, Videos, and Syndication after publishing.

#### Kanban Mode
- Classic 6-column drag-and-drop board: **Ideas → Outline → Drafting → Ready → Scheduled → Published**.
- The **Published** column combines tracked published items with the 6 most recent live Substack posts (deduplicated by canonical URL).

---

### Tab 2: Open Brain Ideas

Continuously scans your Markdown vault (read-only) to surface untapped writing ideas:

- **Folders Scanned:**
  - `01_Inbox/Quick_Captures/`
  - `02_Creation/Podcast_Prep/`
  - `02_Creation/Concepts_&_Themes/` (respecting `publish` and `destinations` frontmatter)
  - `02_Creation/Projects/`
  - `05_Knowledge_Base/Permanent Notes/` *(opt-in only: excluded by default as your standard home for non-Substack keepers; only surfaced if frontmatter explicitly sets `publish: true` or `substack_status: idea|outline|draft|ready`)*
  - Optional extra folders configured via `extraScanDirs` in `publication-manager.json` or `BNLEEZ_PRESS_EXTRA_DIRS`.
  - Optional curated seeds JSON via `BNLEEZ_PRESS_TOPICS`.
- **Smart Scoring:** Automatically ranks notes by recency, word count richness, readiness (`substack_status`), and editorial gap balancing—boosting ideas that fill your **underserved pillars and formats** (shown in the `NEEDS LOVE NEXT` banner).
- **Card Actions:**
  - **`Create Draft .md`** — Copy-and-compiles the full source note into `03_Outputs/Substack/Queue/` with clean YAML frontmatter and a `source_notes: ["[[Source Note]]"]` backlink, preserving your original wiki note untouched.
  - **`+ Add to Ideas`** — Adds a lightweight pipeline card without creating a new `.md` file yet.
  - **`Preview`** — Reads the full Markdown file in a modal without leaving Studio.
  - **`Open ↗`** — Opens the source note in your Markdown editor.
  - **`✕`** — Dismisses the suggestion (recoverable anytime via **`Restore Dismissed`**).

---

### Tab 3: Published & Analytics

- **4 Balance Bar Charts:** Real-time breakdown across **Business Pillars**, **Substack Sections**, **Content Formats**, and **Editorial Lens** (`Notice / Decide / Assess / Adapt`, or your custom `lenses`).
- **Searchable Archive:** Every synced Substack post and Note appears in a sortable table with inline dropdowns to override auto-inferred **Pillar**, **Section**, and **Editorial Lens** (saved to `publishedMeta`).
- **Syndication Share Tracking (`LinkedIn` & `X`):**
  1. Click **`LinkedIn`** or **`X`** to open a pre-filled share composer in your browser.
  2. A **`✓ Mark`** chip appears next to the button—click it once posted to record the share date in `99_System/Publishing/syndication.json`.
  3. Click a shared chip (`LI ✓ Dec 28`) anytime to undo/unmark it.

---

### Tab 4: Pillars & Sections

- **Business Pillars Editor:** Add, rename, recolor, set weekly targets, and edit descriptions for your strategic pillars. Click **`Save Pillars`** to persist.
- **Substack Sections Editor:** Add and configure sections, including optional numeric **Substack Section IDs** (e.g., `123456`) so synced live posts are automatically classified into the right section. Click **`Save Sections`** to persist.
- **✦ Gemini Pro Search & Filter Integration:** Configure authentication backend, choose your Gemini model, save/clear a local API key, and run **`Test Connection`**.
- **Substack Live Sync & Vault Paths:** Displays your publication URL, synced count, file locations, and setup command for optional live Substack drafts.

---

## 5. The Item Inspector Drawer

Click any card in Calendar, Queue, Kanban, or the Published shelf to open the slide-over **Item Inspector Drawer**:

- **Live Status Banner (Top):**
  - If `published`: Emerald banner showing **`✓ Published on Substack · <date>`** (plus auto-sync match reason if auto-reconciled) and **`Open Live Post ↗`**.
  - If unpublished with a fuzzy live match: Emerald **`✦ Live Post Detected on Substack`** banner with **`View Live ↗`** and 1-click **`Mark Published ✓`**.
- **Metadata Fields:** Title, Subtitle/Hook, **Stage** (writing status: `Ideas`, `Outline`, `Drafting`, `Ready`, `Scheduled`, `Published`, `Completed`), **Location** (`Substack` ↔ `Non-Substack (Permanent Notes)`), Format, Pillar, Section, Editorial Lens, **Target Date**, **Published Date**, Substack URL (with live `Open ↗` button), and Working Outline & Notes.
  - **Automatic Location Sync:** Changing **Location** to `Non-Substack (Permanent Notes)` automatically moves the `.md` file to `05_Knowledge_Base/Permanent Notes/`, updates frontmatter (`type: permanent`, `location: non-substack`, `substack_status: not-for-substack`), suppresses Substack auto-publish matching, back-syncs the source note, and keeps the card tracked in Studio so you can still manage its Stage. Switching back to `Substack` moves the file back to `03_Outputs/Substack/`.
  - **Toolbar Location Filter:** Filter Studio views (`Calendar`, `Queue`, `Kanban`) by `All Locations`, `Substack`, or `Non-Substack` (also saved in filter presets).
- **Anchor Pack Spin-Offs:** Checkboxes for `Note`, `Podcast`, `Video`, and `Syndicated`.
- **Format-Specific Pre-Publish Checklists:** Tailored checklists automatically adapt to `article`, `note`, `podcast`, `video`, or `live`.
- **Vault & Substack Actions:**
  - **`Open Draft in Editor ↗`** / **`Preview Draft`**
  - **`Move to Active Desk →`** (shown for drafts inside `Queue/`—moves the file up to `03_Outputs/Substack/` and promotes `idea`/`outline` → `drafting`).
  - **`+ Compile Draft from Source`** / **`+ Create Vault Draft .md`** (for cards without a vault draft yet).
  - **`Open Source Seed ↗`** (when linked to an upstream vault note).
  - **`Copy Rich <Format> & Open Substack ↗`** (shown for `Substack` items; hidden for `Non-Substack` items): single primary read-only handoff that strips YAML frontmatter, cleans Obsidian wikilinks and callouts, copies formatted `text/html` + `text/plain` to your clipboard so one `Ctrl+V` pastes headings, bold/italic, links, lists, and blockquotes cleanly, and opens Substack's native composer or existing draft; switches automatically to **`Open Live <Format> on Substack ↗`** for published posts with a live URL.
- **Drawer Footer:**
  - **`Archive / Retire`** (for vault-backed drafts inside `03_Outputs/Substack/`, excluding `Published/`): Prompts for confirmation, sets `status: archived` in YAML frontmatter, moves the file to `04_Archive/Retired_Substack_Drafts/`, logs the move in `00_Context/change-log.md`, back-syncs `substack_status: archived` to any linked upstream note, and removes the card from active Studio tracking.
  - **`Remove Card`** (for card-only items with no vault file): Removes the tracker entry without touching any files.
  - **`Close`** / **`Save Changes`**.

---

## 6. Live Substack Sync & Auto-Reconciliation

### How Sync Works
- **Public Posts (Cursor-Paginated):** Fetches up to **200** published articles, podcasts, videos, and live broadcasts via `/api/v1/posts?limit=40&cursor=...`, plus recent Substack Notes via `/api/v1/notes`. Cached locally at `~/.cache/bnleez-press/substack-live.json` for 5 minutes (bypass cache anytime with **`↻ Sync`**).
- **Local Published Archive Supplement:** Also indexes metadata from `03_Outputs/Substack/Published/*.md` so matching works even offline or for older posts beyond the 200-post window.

### Multi-Signal Matching & Auto-Reconcile
Whenever `/api/state` runs, bnleez Press compares every pipeline card against live Substack posts and your local `Published/` archive:

| Confidence | Match Signals | Studio Action |
| :--- | :--- | :--- |
| **High (Unambiguous)** | Canonical `substackUrl`, exact normalized title, exact normalized first Markdown heading (`#`/`##`), exact normalized subtitle (≥ 24 chars), or exact 4+ word URL slug | **Auto-promotes** card to `stage: "published"`, records `substackUrl` + `publishedDate`, updates vault draft frontmatter, back-syncs upstream source note, and displays a toast notification. |
| **Fuzzy (Needs Confirmation)** | Title/heading similarity ≥ 78% or ≥ 4 significant overlapping keywords | Never auto-mutates. Surfaces a green **`Live on Substack`** banner at the top of Studio + **`Live · <date>`** badges and 1-click **`Mark Published ✓`** buttons on Calendar, Queue, Kanban, and Drawer. |

- **Manual Override Protection:** If you intentionally move a `published` card back to an earlier stage (`drafting`, `ready`, etc.), Studio sets `ignoreAutoPublish: true` on that item so future syncs will not override your decision.

### Optional: Mirroring Live Substack Drafts

> [!WARNING]
> **Security & Terms of Service Notice:** `connect.sid` is a **full-access session cookie** for your Substack account (anyone with it can publish posts, view subscribers, and change account settings). Treat `~/.config/bnleez-press/substack-cookie` like a password—never share, commit, or sync it to cloud storage. Additionally, using personal session cookies against Substack's undocumented endpoints may conflict with Substack's Terms of Use. This feature is **completely optional**; public post sync works without any cookie.

To display your live Substack.com drafts in a quick-access strip above Studio:
1. Open your Substack publication in your browser → DevTools → Application → Cookies → copy the value of `connect.sid`.
2. Save it locally with strict `0600` permissions (never stored in your vault):
   ```bash
   (umask 077; mkdir -p ~/.config/bnleez-press && read -rs c && printf '%s\n' "$c" > ~/.config/bnleez-press/substack-cookie)
   ```
3. Click **`↻ Sync`** in bnleez Press.

---

## 7. Gemini Pro Search Filters & Reusable Presets

Every main tab (**Studio**, **Open Brain Ideas**, and **Published & Analytics**) includes a **`✦ Gemini Pro`** natural-language bar.

### Example Queries
- **Studio:** *"unscheduled Core Essays articles under 1,000 words"*, *"all podcast drafts with a vault file"*, *"published Field Notes posts"*
- **Open Brain Ideas:** *"substantial notes over 600 words about writing craft"*, *"quick ideas I could turn into Substack Notes"*
- **Published & Analytics:** *"articles not yet shared on LinkedIn"*, *"podcasts from this year missing an X share"*

### What Gemini Pro Returns
1. **Populates Structured Dropdowns** (`Pillar`, `Section`, `Format`, `NDAA`, `Vault Folder`).
2. **Applies Removable Advanced Filter Chips** (`Stage`, `Folder`, `≥ / ≤ word count`, `Scheduled / Unscheduled`, `Published / Unpublished`, `Not shared on LinkedIn / X`, `Has Vault .md`). Click `✕` on any chip to relax just that constraint.
3. **Semantic Ranking & Match Reasons:** When a query involves a topic, audience, or angle beyond exact metadata, Gemini ranks the best matching items first and attaches a purple **`✦ <reason>`** pill to each matched card.

### Saving Reusable Filter Presets
- Click **`+ Save Preset`** on any tab to save your current Gemini or dropdown filter combination under a custom name.
- Presets appear as 1-click pills directly beneath the Gemini bar and are saved in `publication-manager.json` so they sync across all your machines.
- Click `✕` on any preset pill to remove it.

### Authentication Backends (`Pillars & Sections → ✦ Gemini Pro`)
bnleez Press supports three backends (in `Auto` mode, tried in this order):

1. **Google AI Studio Gemini API Key (Fastest, ~1–2s):**
   - Generate a key at [aistudio.google.com](https://aistudio.google.com).
   - Paste it into **Pillars & Sections → ✦ Gemini Pro Search & Filter Integration → Save Gemini Settings** (stored locally at `~/.config/bnleez-press/gemini-key` with `0600` permissions—never synced), or export `GEMINI_API_KEY`.
2. **Antigravity CLI (`agy`) — Zero API Key Needed:**
   - Automatically detected if `agy` is installed and signed in with your Google / Gemini Pro account. Runs in non-interactive JSON print mode without modifying files.
3. **Gemini CLI (`gemini`):**
   - Fallback when configured with a Google Cloud project or API key.

Click **`Test Connection`** in **Pillars & Sections** anytime to verify latency and active model.

---

## 8. YAML Frontmatter & Two-Way Vault Sync

### Drafts in `03_Outputs/Substack/`
When bnleez Press creates or updates a draft, it reads and writes clean YAML frontmatter while keeping the Markdown body intact:

```yaml
---
id: "202612291200"
title: "Your Article Title"
type: output
format: essay
content_type: article
status: draft          # idea | outline | draft | ready | scheduled | published | archived
visibility: public
created: "2026-12-29"
updated: "2026-12-29"
summary: "Short summary."
target: substack
subtitle: "Reader-facing subtitle"
pillar: "Core Essays"
ndaa: "Decide"
newsletter_section: "Main"
target_date: "2026-01-07"
published_date: "2026-01-07"
substack_url: "https://yourpublication.substack.com/p/your-article-slug"
workflow: write-first
source_notes:
  - "[[Upstream Source Note]]"
tags:
  - substack-essay
---
```

### Upstream Source Back-Sync
If a draft links to an upstream source note via `source_notes: ["[[Note Name]]"]` (in `02_Creation/`, `05_Knowledge_Base/Permanent Notes/`, or `01_Inbox/`), updating the draft's stage automatically updates the upstream note's frontmatter:
- `substack_status` (`idea`, `outline`, `draft`, `ready`, `scheduled`, `published`, or `archived`)
- `substack_url` (when set)
- `substack_published_date` (real Substack publish date when published)
- `updated` (current date)

---

## 9. Configuration, Environment Variables & Data Files

### Environment Variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `BNLEEZ_PRESS_PORT` | `47821` | Local HTTP port (always bound to `127.0.0.1`). |
| `BNLEEZ_PRESS_VAULT` | Auto-discovered (`~/Write`, `~/Drive/W/Write`, or mounted `Google Drive/W/Write`) | Path to your Markdown vault root. |
| `BNLEEZ_PRESS_DRIVE` | Parent drive directory | Optional external root for resolving `drive:` portable paths. |
| `BNLEEZ_PRESS_PUBLICATION_URL` | `publication-manager.json` (`https://example.substack.com`) | Your Substack base URL. |
| `BNLEEZ_PRESS_X_URL` | *(empty)* | Optional X profile URL (e.g. `https://x.com/yourhandle`) surfaced in the Publish quick menu. |
| `BNLEEZ_PRESS_EXTRA_DIRS` | *(empty)* | Optional colon-separated extra directories to scan for ideas. |
| `BNLEEZ_PRESS_TOPICS` | *(empty)* | Optional path to a JSON file of curated seed topics. |
| `BNLEEZ_PRESS_COOKIE` | `~/.config/bnleez-press/substack-cookie` | Optional `0600` file holding Substack `connect.sid`. |
| `BNLEEZ_PRESS_EDITOR` | `omawrite`, else `xdg-open` | Preferred local Markdown editor binary. |
| `BNLEEZ_PRESS_SCAN_FUSE_SPOKES` | `0` | Set to `1` to force scanning extra directories even on FUSE mounts. |
| `GEMINI_API_KEY` / `GOOGLE_API_KEY` | `~/.config/bnleez-press/gemini-key` | Optional Gemini API key (overrides local key file). |

### Local vs. Synced Files

| File | Synced Across PCs? | Purpose |
| :--- | :---: | :--- |
| `<VAULT>/99_System/Publishing/publication-manager.json` | Yes (with vault) | Pipeline cards, pillars, sections, `publishedMeta`, `geminiSettings` (mode/model only), `filterPresets`, `archivedItems`, plus optional `lensLabel`, `lenses`, and `seriesRoutes` (tag → `Queue/<Folder>` mapping). |
| `<VAULT>/99_System/Publishing/syndication.json` | Yes (with vault) | LinkedIn and X share dates. |
| `~/.config/bnleez-press/gemini-key` (`0600`) | **No (local only)** | Optional Gemini API key. |
| `~/.config/bnleez-press/substack-cookie` (`0600`) | **No (local only)** | Optional Substack `connect.sid` cookie. |
| `~/.cache/bnleez-press/substack-live.json` (`0600`) | **No (local cache)** | 5-minute cache of public Substack posts & notes. |

---

## 10. Keyboard Shortcuts

| Shortcut | Action |
| :--- | :--- |
| `N` | Open **+ New Idea / Draft** modal (when not typing in a field). |
| `R` | Force full **↻ Sync** (vault + live Substack + auto-reconcile). |
| `Enter` *(in Gemini bar)* | Run **`✦ Tailor Filters`** for the current tab. |
| `Esc` | Close active modal, Item Inspector Drawer, or Substack dropdown menu. |

---

## 11. Local HTTP API Reference

All endpoints are served exclusively on `http://127.0.0.1:47821` with `Cache-Control: no-store`.

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/api/state` (`?force=1`) | Returns full app state (items, live Substack posts/drafts, analytics, vault suggestions, Gemini status, presets). |
| `GET` | `/api/note?path=<rel>` | Reads a non-restricted vault note for the Preview modal. |
| `POST` | `/api/items` | Creates a pipeline item (and optionally compiles a `.md` draft). |
| `POST` | `/api/items/update` | Updates card fields, spin-offs, checklist, dates, and syncs YAML frontmatter + upstream source note. |
| `POST` | `/api/items/reconcile` | Marks one or more fuzzy-matched drafts as `published` with their live Substack URL and publish date. |
| `POST` | `/api/items/promote-active` | Moves a queued draft from `03_Outputs/Substack/Queue/` or `03_Outputs/X/Queue/` up to its Active Desk. |
| `POST` | `/api/items/publish-x` | Marks an X Article `published`, records `x_url` and `published_date`, moves the file into `03_Outputs/X/Published/`, logs in `00_Context/change-log.md`, and back-syncs upstream `source_notes`. |
| `POST` | `/api/items/adapt-x` | Copy-compiles a Substack draft or published post into `03_Outputs/X/Queue/` as a `workflow: cross-post` X Article with a `## Companion X Promo Post (Optional)` block. |
| `POST` | `/api/items/archive` | Zero-Deletion retirement: sets `status: archived`, moves to `04_Archive/Retired_Substack_Drafts/` or `Retired_X_Drafts/`, logs in `00_Context/change-log.md`, removes card. |
| `POST` | `/api/items/move-permanent` | Moves a non-Substack keeper to `05_Knowledge_Base/Permanent Notes/`, sets `type: permanent` + `substack_status: not-for-substack`, logs in `00_Context/change-log.md`, back-syncs source note, removes card. |
| `POST` | `/api/items/remove` | Removes a card-only item from `publication-manager.json` without touching vault files. |
| `POST` | `/api/brain/dismiss` | Hides an Open Brain suggestion ID. |
| `POST` | `/api/brain/reset-dismissed` | Restores all dismissed suggestions. |
| `POST` | `/api/published/tag` | Saves manual pillar/section/NDAA/format overrides for a published URL. |
| `POST` | `/api/published/share` | Marks or unmarks LinkedIn (`linkedin`) or X (`x`) share date in `syndication.json`. |
| `POST` | `/api/taxonomy` | Saves updated `pillars` and/or `sections`. |
| `POST` | `/api/gemini/config` | Saves `mode`/`model` and optionally saves or clears the local `0600` Gemini API key. |
| `POST` | `/api/gemini/test` | Runs a connectivity probe against the selected Gemini backend and reports latency. |
| `POST` | `/api/gemini/filter` | Translates a natural-language query into structured filters, semantic matches, and match reasons. |
| `POST` | `/api/presets/save` | Saves or updates a reusable filter preset. |
| `POST` | `/api/presets/delete` | Deletes a saved filter preset. |
| `POST` | `/api/open` | Opens an `http(s)` URL in your default browser or a local vault file in your editor. |

---

## 12. Privacy, Security & Troubleshooting

### Privacy & Security Guarantees
- **Loopback-Only Binding & CSRF / DNS-Rebinding Protection:** The HTTP server binds strictly to `127.0.0.1`, validates the `Host` header (`127.0.0.1` / `localhost` only), rejects cross-origin `Origin` / `Referer` / `Sec-Fetch-Site` POST requests, requires `Content-Type: application/json`, and sets `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, and a strict `Content-Security-Policy`.
- **Hard Privacy Firewall (Symlink- & Traversal-Safe):** `brain_scanner.py`, `/api/note`, and `/api/open` resolve `os.path.realpath` before validating boundaries. They strictly block reading, scanning, or opening anything outside the vault (or explicitly configured `BNLEEZ_PRESS_DRIVE`), hidden (`.`-prefixed) files/directories, notes with `visibility: restricted`, and sensitive directories (`Restricted`, `Personal_Records`, `People`, `Journal`, `Grades`, `Roster`, `Rosters`, `04_Archive`, `99_System`, `.obsidian`, `.trash`, `.git`). `/api/open` restricts local files strictly to `.md`, `.markdown`, and `.txt` notes.
- **Secret Isolation & HTTPS Enforcement:** Cookie and API key files enforce `0600` permissions (`read_api_key()` and `read_cookie_status()` refuse world/group-readable files with status `insecure`). Cookies are strictly refused over non-`https://` URLs. Gemini API keys are sent via the `x-goog-api-key` HTTP header, never in URL query strings.
- **Minimal Gemini Context:** Only compact, non-restricted catalog metadata (titles, tags, pillars, word counts, short excerpts/notes ≤ 140 chars) is sent during filter tailoring—never full private note bodies. Note that unpublished draft titles and short working-note snippets *are* included when you run a Studio-tab Gemini query.

### Troubleshooting

- **UI updates aren't showing after pulling a new commit:**
  1. Restart the server so Python reloads backend modules: `systemctl --user restart bnleez-press.service`.
  2. Hard-refresh your browser tab (`Ctrl+Shift+R`).
- **`Published & Analytics` shows `0` right after waking from sleep:**
  - Wait for Wi-Fi/network to reconnect, then press `R` (or click **`↻ Sync`**) to refresh the Substack API cache.
- **`Live Drafts Cookie: insecure` in Pillars & Sections:**
  - Tighten permissions on your cookie file: `chmod 600 ~/.config/bnleez-press/substack-cookie`.
- **`Open Draft in Editor` doesn't launch your editor under `systemd --user`:**
  - Set `BNLEEZ_PRESS_EDITOR` (e.g., `obsidian`, `omawrite`, `code`, or `xdg-open`) in your systemd unit, or ensure `WAYLAND_DISPLAY` / `DISPLAY` is exported to `systemd --user`.
- **Gemini Pro says "Not Configured":**
  - Open **Pillars & Sections → ✦ Gemini Pro Search & Filter Integration** and either paste a Google AI Studio API key (fastest) or ensure `agy` (Antigravity CLI) is signed in on your `PATH`, then click **`Test Connection`**.
