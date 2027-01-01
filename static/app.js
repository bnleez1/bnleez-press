(() => {
  let state = null;
  let activeView = "pipeline";
  let pipeMode = localStorage.getItem("bnleezPressPipeMode") || localStorage.getItem("substackStudioPipeMode") || "calendar";
  if (!["calendar", "queue", "kanban"].includes(pipeMode)) pipeMode = "calendar";
  const savedShowPub = localStorage.getItem("bnleezPressShowPublished") ?? localStorage.getItem("substackStudioShowPublished");
  let showPublishedInStudio = savedShowPub !== "0";
  const savedShowComp = localStorage.getItem("bnleezPressShowCompleted");
  let showCompletedInStudio = savedShowComp === "1";
  let weekOffset = 0;
  let activeDrawerId = null;
  let draggedItemId = null;
  let previewFilePath = "";
  const pendingShares = new Set();

  function emptyGeminiScope() {
    return {
      query: "",
      summary: "",
      suggestedPresetName: "",
      model: "",
      backend: "",
      error: "",
      filters: {},
      useSemanticIds: false,
      matchedIds: [],
      reasons: {},
      activePresetId: "",
      loading: false,
    };
  }
  const geminiState = {
    pipeline: emptyGeminiScope(),
    brain: emptyGeminiScope(),
    published: emptyGeminiScope(),
  };

  const SPINOFFS = [
    { key: "note", label: "Note" },
    { key: "xArticle", label: "X Article" },
    { key: "podcast", label: "Podcast" },
    { key: "video", label: "Video" },
    { key: "syndicated", label: "Syndicated" },
  ];

  const QUEUE_BUCKETS = [
    {
      id: "active",
      label: "Active Draft",
      dot: "#89b4fa",
      stages: ["drafting", "ready"],
      dropStage: "drafting",
      wipLimit: 2,
      emptyText: "No active drafts. Pull an item from Up Next or click + New Idea / Draft.",
    },
    {
      id: "next",
      label: "Up Next",
      dot: "#94e2d5",
      stages: ["outline", "idea"],
      dropStage: "outline",
      wipLimit: null,
      emptyText: "Queue is clear. Promote a seed from Open Brain Ideas.",
    },
    {
      id: "scheduled",
      label: "Scheduled",
      dot: "#fab387",
      stages: ["scheduled"],
      dropStage: "scheduled",
      wipLimit: null,
      emptyText: "Nothing scheduled yet. Drag a draft onto a week above or mark it Scheduled.",
    },
  ];

  const STAGE_META = {
    idea: { label: "Ideas", dot: "#cba6f7" },
    outline: { label: "Outline", dot: "#94e2d5" },
    drafting: { label: "Drafting", dot: "#89b4fa" },
    ready: { label: "Ready", dot: "#f9e2af" },
    scheduled: { label: "Scheduled", dot: "#fab387" },
    published: { label: "Published", dot: "#a6e3a1" },
    completed: { label: "Completed", dot: "#89dceb" },
  };

  function itemLocation(it) {
    if (it?.location === "non-substack") return "non-substack";
    if (it?.location === "x") return "x";
    if (String(it?.vaultPath || "").startsWith("05_Knowledge_Base/Permanent Notes/")) return "non-substack";
    if (String(it?.vaultPath || "").startsWith("03_Outputs/X/")) return "x";
    if (it?.format === "x-article") return "x";
    return "substack";
  }

  function locationLabel(loc) {
    if (loc === "non-substack") return "Permanent Notes";
    if (loc === "x") return "X Articles";
    return "Substack";
  }

  function renderLocationPill(it) {
    const loc = itemLocation(it);
    if (loc === "non-substack") {
      return `<span class="pill pill-loc-non-substack" title="Stored in 05_Knowledge_Base/Permanent Notes/">Permanent Notes</span>`;
    }
    if (loc === "x") {
      return `<span class="pill pill-loc-x" title="X Articles workspace (03_Outputs/X/)">𝕏 Articles</span>`;
    }
    return `<span class="pill pill-loc-substack" title="Substack publishing pipeline">Substack</span>`;
  }

  const CHECKLISTS = {
    article: [
      "Title & Substack subtitle sharpened",
      "Business Pillar & Substack Section assigned",
      "Source notes linked & citations verified",
      "Pasted into Substack editor & formatted",
      "LinkedIn & X syndication angle drafted",
    ],
    "x-article": [
      "Headline clearly states What, Who, and The Promise",
      "summary, pillar, ndaa, workflow & source_notes populated",
      "Privacy check passed (all classroom examples anonymized)",
      "X Article formatting check (clean headers/bullets/quotes; no broken tables)",
      "Published with x_url & moved to 03_Outputs/X/Published/",
    ],
    note: [
      "Single clear insight or provocation",
      "Business Pillar tagged",
      "Posted in Substack Notes",
    ],
    podcast: [
      "Cold open & essential question outlined",
      "Recorded & edited cleanly",
      "Episode show notes & timestamps written",
      "Uploaded to Substack Podcast section",
      "Shared on LinkedIn & X",
    ],
    video: [
      "Visual hook & demo beats outlined",
      "Screen/camera recorded in OBS",
      "Uploaded to Substack Video post",
      "Companion text & links added",
    ],
    live: [
      "Topic & talking points outlined",
      "Scheduled & announced on Substack",
      "Replay titled & categorized after stream",
    ],
  };

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  function esc(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  let toastTimer = null;
  function showToast(msg) {
    const el = $("#toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), 2800);
  }

  async function apiGet(url) {
    const r = await fetch(url, { cache: "no-store" });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return r.json();
  }

  async function apiPost(url, body) {
    const r = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
    let data = null;
    try {
      data = await r.json();
    } catch {
      data = null;
    }
    if (!r.ok) {
      throw new Error(data?.error || `HTTP ${r.status}`);
    }
    return data ?? {};
  }

  function normalizeUrl(raw) {
    const s = String(raw || "").trim();
    if (!s) return "";
    if (/^https?:\/\//i.test(s)) return s;
    if (/^[a-z0-9.-]+\.[a-z]{2,}(\/|$)/i.test(s)) return `https://${s}`;
    return s;
  }

  function validWebUrl(raw) {
    const u = normalizeUrl(raw);
    if (!u) return "";
    try {
      const parsed = new URL(u);
      if ((parsed.protocol === "https:" || parsed.protocol === "http:") && parsed.hostname.includes(".")) {
        return parsed.href;
      }
    } catch {
      return "";
    }
    return "";
  }

  function openExternal(target, opts = {}) {
    const clean = String(target || "").trim();
    if (!clean) return;
    const isPath = clean.startsWith("/");
    const resolved = isPath ? clean : normalizeUrl(clean);
    const payload = { target: resolved };
    if (opts.app) payload.app = opts.app;
    const failMsg = opts.app === "write"
      ? "Could not open draft in Write"
      : (isPath ? "Could not open file" : "Could not open URL in default browser");
    apiPost("/api/open", payload).catch(() => showToast(failMsg));
  }

  function safeColor(color, fallback = "#89b4fa") {
    const c = String(color || "").trim();
    return /^#[0-9a-fA-F]{3,8}$/.test(c) ? c : fallback;
  }

  function pillarColor(name) {
    const p = (state?.pillars || []).find((x) => x.name === name);
    return safeColor(p?.color, "#89b4fa");
  }

  function sectionColor(name) {
    const s = (state?.sections || []).find((x) => x.name === name);
    return safeColor(s?.color, "#94e2d5");
  }

  function shortDate(iso) {
    if (!iso || !/^\d{4}-\d{2}-\d{2}/.test(iso)) return "";
    const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
    const dt = new Date(y, m - 1, d);
    const sameYear = dt.getFullYear() === new Date().getFullYear();
    return dt.toLocaleDateString("en-US", sameYear ? { month: "short", day: "numeric" } : { month: "short", day: "numeric", year: "numeric" });
  }

  function publishedDateOf(it) {
    return (it?.publishedDate || it?.livePost?.date || "").slice(0, 10);
  }

  function completedDateOf(it) {
    return (it?.completedDate || "").slice(0, 10);
  }

  function liveUrlOf(it) {
    if (itemLocation(it) === "x") {
      return validWebUrl(it?.xUrl || it?.livePost?.url);
    }
    return validWebUrl(it?.livePost?.url || it?.substackUrl);
  }

  function canonUrlClient(u) {
    const clean = validWebUrl(u);
    if (!clean) return "";
    try {
      const p = new URL(clean);
      const host = p.hostname.replace(/^www\./i, "").toLowerCase();
      return `${host}${p.pathname.replace(/\/+$/, "").toLowerCase()}`;
    } catch {
      return "";
    }
  }

  async function reconcileItems(targets, label) {
    if (!targets || !targets.length) return;
    try {
      await apiPost("/api/items/reconcile", { items: targets });
      showToast(label || (targets.length === 1 ? "Marked Published & synced vault" : `Marked ${targets.length} articles Published`));
      await refreshState(false);
    } catch {
      showToast("Failed to mark item as published");
    }
  }

  function substackComposeUrl(fmt) {
    if (fmt === "note") return "https://substack.com/notes";
    if (fmt === "podcast") return `${state.publicationUrl}/publish/post?type=podcast`;
    if (fmt === "video") return `${state.publicationUrl}/publish/post?type=video`;
    if (fmt === "live") return `${state.publicationUrl}/publish/posts`;
    return `${state.publicationUrl}/publish/post?type=newsletter`;
  }

  function xComposeUrl() {
    return "https://x.com/compose/articles";
  }

  function isLivePublishedUrl(u) {
    const s = validWebUrl(u);
    return Boolean(s && /\/p\/|substack\.com\/@|x\.com\/|twitter\.com\//i.test(s));
  }

  function formatLabel(fmt) {
    const f = String(fmt || "post").trim().toLowerCase();
    if (!f) return "Post";
    if (f === "x-article") return "X Article";
    return f.charAt(0).toUpperCase() + f.slice(1);
  }

  function stripYamlFrontmatter(raw) {
    const text = String(raw || "");
    return text.replace(/^\uFEFF?---\r?\n[\s\S]*?\r?\n---\r?\n?/, "").trim();
  }

  function stripHtmlComments(raw) {
    return String(raw || "").replace(/<!--[\s\S]*?-->/g, "");
  }

  function splitXArticleAndPromo(md) {
    const cleaned = stripHtmlComments(stripYamlFrontmatter(md)).replace(/\r\n?/g, "\n");
    const m = cleaned.match(/(?:\n[ \t]*---[ \t]*\n+)?^##[ \t]+Companion[ \t]+X[ \t]+Promo[ \t]+Post\b.*$/im);
    if (!m || m.index === undefined) {
      return { articleMd: cleaned.trim(), promoText: "" };
    }
    const articleMd = cleaned.slice(0, m.index).trim();
    const afterHeading = cleaned.slice(m.index + m[0].length).trim();
    const promoLines = afterHeading
      .split("\n")
      .map((ln) => ln.replace(/^\s*>\s?/, "").trimEnd())
      .filter((ln) => !/^\[Draft\s+1[–-]3\s+line\s+feed\s+hook\s+here\]$/i.test(ln.trim()));
    const promoText = cleanObsidianSyntax(promoLines.join("\n")).trim();
    return { articleMd, promoText };
  }

  function cleanObsidianSyntax(raw) {
    let text = String(raw || "");
    // Strip Obsidian comments %% ... %%
    text = text.replace(/%%[\s\S]*?%%/g, "");
    // Obsidian embeds ![[file|caption]] -> caption or placeholder for images
    text = text.replace(/!\[\[([^\]|]+)(?:\|([^\]]+))?\]\]/g, (_, target, alias) => {
      const a = String(alias || "").trim();
      if (a) return a;
      const t = String(target || "").trim();
      if (/\.(png|jpe?g|gif|webp|svg)$/i.test(t)) return `[Image: ${t}]`;
      return t;
    });
    // Obsidian wikilinks [[Target#Heading|Alias]] -> Alias / Heading / Target
    text = text.replace(/\[\[([^\]|]+)(?:\|([^\]]+))?\]\]/g, (_, target, alias) => {
      const a = String(alias || "").trim();
      if (a) return a;
      const t = String(target || "").trim();
      const hashIdx = t.indexOf("#");
      return hashIdx >= 0 ? (t.slice(hashIdx + 1).trim() || t.slice(0, hashIdx).trim()) : t;
    });
    return text;
  }

  function safeHref(url) {
    const u = String(url || "").trim().replace(/^<|>$/g, "");
    if (/^(https?:\/\/|mailto:)/i.test(u) && !/\s/.test(u)) return u;
    return "";
  }

  function renderInlineMarkdown(raw, sharedTokens) {
    const isRoot = !sharedTokens;
    const tokens = sharedTokens || [];
    let s = String(raw || "");
    const hold = (html) => {
      const idx = tokens.length;
      tokens.push(html);
      return `\u0000T${idx}\u0000`;
    };

    // 1. Inline code spans (double or single backticks) — protect before Obsidian/link parsing
    s = s.replace(/``([^`]+)``|`([^`\n]+)`/g, (_, dbl, sgl) => {
      return hold(`<code>${esc(dbl !== undefined ? dbl.trim() : sgl)}</code>`);
    });

    // 2. Clean Obsidian wikilinks, embeds, and comments outside code spans
    s = cleanObsidianSyntax(s);

    // 3. Images ![alt](url)
    s = s.replace(/!\[([^\]]*)\]\(([^)\s]+)(?:\s+"[^"]*")?\)/g, (_, alt, url) => {
      const href = safeHref(url);
      if (!href) return alt ? esc(alt) : "";
      return hold(`<img src="${esc(href)}" alt="${esc(alt)}">`);
    });

    // 4. Links [label](url)
    s = s.replace(/\[([^\]]+)\]\(([^)\s]+)(?:\s+"[^"]*")?\)/g, (_, label, url) => {
      const href = safeHref(url);
      const inner = renderInlineMarkdown(label, tokens);
      if (!href) return hold(inner);
      return hold(`<a href="${esc(href)}">${inner}</a>`);
    });

    // 5. Escape all remaining raw HTML
    s = esc(s);

    // 6. Bold + italic, bold, italic, strikethrough (word-boundary safe for underscores)
    s = s.replace(/\*\*\*([^\s*](?:[^*]*?[^\s*])?)\*\*\*/g, "<strong><em>$1</em></strong>");
    s = s.replace(/\*\*([^\s*](?:[^*]*?[^\s*])?)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/(^|[^\w])__([^\s_](?:[^_]*?[^\s_])?)__(?=[^\w]|$)/g, "$1<strong>$2</strong>");
    s = s.replace(/\*([^\s*](?:[^*]*?[^\s*])?)\*/g, "<em>$1</em>");
    s = s.replace(/(^|[^\w])_([^\s_](?:[^_]*?[^\s_])?)_(?=[^\w]|$)/g, "$1<em>$2</em>");
    s = s.replace(/~~([^\s~](?:[^~]*?[^\s~])?)~~/g, "<s>$1</s>");

    // 7. Restore protected tokens at root (iteratively for nested tokens such as code inside links)
    if (isRoot) {
      let guard = 0;
      while (/\u0000T(\d+)\u0000/.test(s) && guard++ < 8) {
        s = s.replace(/\u0000T(\d+)\u0000/g, (_, idx) => tokens[Number(idx)] || "");
      }
    }
    return s;
  }

  function isTableSeparator(line) {
    return /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(line || "");
  }

  function splitTableRow(line) {
    let trimmed = String(line || "").trim();
    if (trimmed.startsWith("|")) trimmed = trimmed.slice(1);
    if (trimmed.endsWith("|")) trimmed = trimmed.slice(0, -1);
    return trimmed.split("|").map((c) => c.trim());
  }

  function markdownToRichHtml(md, opts = {}) {
    const xMode = Boolean(opts.xMode);
    const cleaned = stripHtmlComments(stripYamlFrontmatter(md)).replace(/\r\n?/g, "\n");
    const lines = cleaned.split("\n");
    const out = [];
    let i = 0;
    let tablesConverted = 0;

    const isBlockStart = (idx) => {
      const ln = lines[idx] || "";
      if (!ln.trim()) return true;
      if (/^\s*(```|~~~)/.test(ln)) return true;
      if (/^\s{0,3}#{1,6}\s+/.test(ln)) return true;
      if (/^\s{0,3}(?:[-*_]\s*){3,}$/.test(ln)) return true;
      if (/^\s{0,3}>\s?/.test(ln)) return true;
      if (/^\s*[-*+]\s+/.test(ln)) return true;
      if (/^\s*\d+\.\s+/.test(ln)) return true;
      if (ln.includes("|") && idx + 1 < lines.length && isTableSeparator(lines[idx + 1])) return true;
      return false;
    };

    while (i < lines.length) {
      const line = lines[i];

      if (!line.trim()) {
        i++;
        continue;
      }

      // Fenced code block
      const fenceMatch = line.match(/^\s*(```|~~~)/);
      if (fenceMatch) {
        const fence = fenceMatch[1];
        const codeLines = [];
        i++;
        while (i < lines.length && !new RegExp(`^\\s*${fence}\\s*$`).test(lines[i])) {
          codeLines.push(lines[i]);
          i++;
        }
        if (i < lines.length) i++;
        out.push(`<pre><code>${esc(codeLines.join("\n"))}</code></pre>`);
        continue;
      }

      // Heading
      const hMatch = line.match(/^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$/);
      if (hMatch) {
        const level = hMatch[1].length;
        out.push(`<h${level}>${renderInlineMarkdown(hMatch[2])}</h${level}>`);
        i++;
        continue;
      }

      // Horizontal rule
      if (/^\s{0,3}(?:[-*_]\s*){3,}$/.test(line)) {
        out.push("<hr>");
        i++;
        continue;
      }

      // Blockquote (supports Obsidian callouts & nested blocks)
      if (/^\s{0,3}>\s?/.test(line)) {
        const qLines = [];
        while (i < lines.length && /^\s{0,3}>\s?/.test(lines[i])) {
          qLines.push(lines[i].replace(/^\s{0,3}>\s?/, ""));
          i++;
        }
        if (qLines.length) {
          const callout = qLines[0].match(/^\[!([A-Za-z0-9_-]+)\][+-]?\s*(.*)$/);
          if (callout) {
            const cTitle = callout[2].trim() || (callout[1].charAt(0).toUpperCase() + callout[1].slice(1).toLowerCase());
            qLines[0] = `**${cTitle}**`;
          }
        }
        const innerHtml = markdownToRichHtml(qLines.join("\n"), { xMode }).html;
        out.push(`<blockquote>${innerHtml}</blockquote>`);
        continue;
      }

      // Markdown table (degrade to bulleted list in xMode since X Articles breaks raw HTML tables)
      if (line.includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
        const headers = splitTableRow(line);
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].trim() && lines[i].includes("|")) {
          rows.push(splitTableRow(lines[i]));
          i++;
        }
        if (xMode) {
          tablesConverted += 1;
          const liItems = rows.map((r) => {
            const parts = r.map((cell, idx) => {
              const h = headers[idx] ? `<strong>${renderInlineMarkdown(headers[idx])}:</strong> ` : "";
              return `${h}${renderInlineMarkdown(cell)}`;
            }).filter(Boolean);
            return `<li>${parts.join(" — ")}</li>`;
          });
          if (liItems.length) {
            out.push(`<ul>${liItems.join("")}</ul>`);
          }
        } else {
          const thead = `<thead><tr>${headers.map((h) => `<th>${renderInlineMarkdown(h)}</th>`).join("")}</tr></thead>`;
          const tbody = rows.length
            ? `<tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${renderInlineMarkdown(c)}</td>`).join("")}</tr>`).join("")}</tbody>`
            : "";
          out.push(`<table>${thead}${tbody}</table>`);
        }
        continue;
      }

      // Unordered or ordered list
      if (/^\s*[-*+]\s+/.test(line) || /^\s*\d+\.\s+/.test(line)) {
        const isOrdered = /^\s*\d+\.\s+/.test(line);
        const tag = isOrdered ? "ol" : "ul";
        const itemRe = isOrdered ? /^\s*\d+\.\s+(.*)$/ : /^\s*[-*+]\s+(.*)$/;
        const items = [];
        while (i < lines.length) {
          const m = lines[i].match(itemRe);
          if (!m) break;
          let itemText = m[1];
          // Task list checkbox formatting
          itemText = itemText.replace(/^\[ \]\s+/, "☐ ").replace(/^\[[xX]\]\s+/, "☑ ");
          i++;
          // Continuation lines indented beneath the list item
          while (i < lines.length && /^\s{2,}\S/.test(lines[i]) && !/^\s*[-*+]\s+/.test(lines[i]) && !/^\s*\d+\.\s+/.test(lines[i])) {
            itemText += " " + lines[i].trim();
            i++;
          }
          items.push(`<li>${renderInlineMarkdown(itemText)}</li>`);
        }
        out.push(`<${tag}>${items.join("")}</${tag}>`);
        continue;
      }

      // Paragraph
      const pLines = [];
      while (i < lines.length && !isBlockStart(i)) {
        pLines.push(lines[i]);
        i++;
      }
      if (pLines.length) {
        let pHtml = "";
        for (let k = 0; k < pLines.length; k++) {
          const cur = pLines[k];
          const hardBreak = / {2,}$|\\$/.test(cur);
          const stripped = cur.replace(/\\$/, "").trim();
          pHtml += renderInlineMarkdown(stripped);
          if (k < pLines.length - 1) pHtml += hardBreak ? "<br>" : " ";
        }
        out.push(`<p>${pHtml}</p>`);
      } else {
        i++;
      }
    }

    return { html: out.join("\n"), tablesConverted };
  }

  function markdownToSubstackHtml(md) {
    return markdownToRichHtml(md, { xMode: false }).html;
  }

  async function copyToClipboard(text) {
    const payload = String(text || "");
    if (!payload) return false;
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(payload);
        return true;
      }
    } catch {
      // fall through to execCommand fallback
    }
    try {
      const ta = document.createElement("textarea");
      ta.value = payload;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      ta.style.pointerEvents = "none";
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      const ok = document.execCommand("copy");
      document.body.removeChild(ta);
      return ok;
    } catch {
      return false;
    }
  }

  async function copyRichToClipboard(html, plainText) {
    const htmlStr = String(html || "").trim();
    const plainStr = String(plainText || "").trim();
    if (!htmlStr && !plainStr) return "";

    // Tier 1: Modern Clipboard API with text/html + text/plain
    if (
      htmlStr
      && navigator.clipboard
      && typeof navigator.clipboard.write === "function"
      && typeof ClipboardItem !== "undefined"
      && window.isSecureContext
    ) {
      try {
        await navigator.clipboard.write([
          new ClipboardItem({
            "text/html": new Blob([htmlStr], { type: "text/html" }),
            "text/plain": new Blob([plainStr || htmlStr], { type: "text/plain" }),
          }),
        ]);
        return "rich";
      } catch {
        // fall through to copy-event rich fallback
      }
    }

    // Tier 2: copy-event interceptor (sets text/html + text/plain without injecting HTML into DOM)
    if (htmlStr) {
      let intercepted = false;
      const onCopy = (e) => {
        if (!e.clipboardData) return;
        e.preventDefault();
        e.clipboardData.setData("text/html", htmlStr);
        e.clipboardData.setData("text/plain", plainStr || htmlStr);
        intercepted = true;
      };
      try {
        const ta = document.createElement("textarea");
        ta.value = plainStr || " ";
        ta.setAttribute("readonly", "");
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        ta.style.pointerEvents = "none";
        document.addEventListener("copy", onCopy, true);
        document.body.appendChild(ta);
        ta.focus();
        ta.select();
        const ok = document.execCommand("copy");
        document.removeEventListener("copy", onCopy, true);
        document.body.removeChild(ta);
        if (ok && intercepted) return "rich";
      } catch {
        document.removeEventListener("copy", onCopy, true);
      }
    }

    // Tier 3: Plain-text fallback
    return (await copyToClipboard(plainStr)) ? "plain" : "";
  }

  async function handoffToSubstack(it, overrides = {}) {
    if (!it) return;
    const fmt = overrides.format || it.format || "article";
    const targetUrl = validWebUrl(overrides.substackUrl ?? it.substackUrl) || substackComposeUrl(fmt);
    let mdSource = "";
    let fromVault = false;

    if (it.vaultPath) {
      try {
        const res = await apiGet(`/api/note?path=${encodeURIComponent(it.vaultPath)}`);
        mdSource = stripYamlFrontmatter(res.content || "");
        if (mdSource) fromVault = true;
      } catch {
        mdSource = "";
      }
    }

    if (!mdSource) {
      const title = (overrides.title ?? it.title ?? "").trim();
      const subtitle = (overrides.subtitle ?? it.subtitle ?? "").trim();
      const notes = (overrides.notes ?? it.notes ?? "").trim();
      const parts = [];
      if (title) parts.push(`# ${title}`);
      if (subtitle) parts.push(`*${subtitle}*`);
      if (notes) parts.push(notes);
      mdSource = parts.join("\n\n");
    }

    const plainText = cleanObsidianSyntax(mdSource).trim();
    const richHtml = mdSource ? markdownToSubstackHtml(mdSource) : "";
    const copyMode = (richHtml || plainText) ? await copyRichToClipboard(richHtml, plainText) : "";
    openExternal(targetUrl);

    if (copyMode === "rich") {
      showToast(fromVault
        ? "Copied formatted HTML draft — press Ctrl+V in Substack"
        : "Copied formatted HTML — press Ctrl+V in Substack");
    } else if (copyMode === "plain") {
      showToast(fromVault
        ? "Copied draft text — press Ctrl+V in Substack"
        : "Copied text — press Ctrl+V in Substack");
    } else {
      showToast("Opened Substack composer (nothing to copy)");
    }
  }

  async function handoffToX(it, overrides = {}) {
    if (!it) return;
    const targetUrl = validWebUrl(overrides.xUrl ?? it.xUrl) || xComposeUrl();
    let mdSource = "";
    let fromVault = false;

    if (it.vaultPath) {
      try {
        const res = await apiGet(`/api/note?path=${encodeURIComponent(it.vaultPath)}`);
        mdSource = res.content || "";
        if (stripYamlFrontmatter(mdSource)) fromVault = true;
      } catch {
        mdSource = "";
      }
    }

    if (!mdSource) {
      const title = (overrides.title ?? it.title ?? "").trim();
      const subtitle = (overrides.subtitle ?? it.subtitle ?? "").trim();
      const notes = (overrides.notes ?? it.notes ?? "").trim();
      const parts = [];
      if (title) parts.push(`# ${title}`);
      if (subtitle) parts.push(`*${subtitle}*`);
      if (notes) parts.push(notes);
      mdSource = parts.join("\n\n");
    }

    const { articleMd } = splitXArticleAndPromo(mdSource);
    const plainText = cleanObsidianSyntax(articleMd).trim();
    const { html: richHtml, tablesConverted } = articleMd ? markdownToRichHtml(articleMd, { xMode: true }) : { html: "", tablesConverted: 0 };
    const copyMode = (richHtml || plainText) ? await copyRichToClipboard(richHtml, plainText) : "";
    openExternal(targetUrl);

    const tableNote = tablesConverted > 0 ? ` (${tablesConverted} table${tablesConverted > 1 ? "s" : ""} converted to lists)` : "";
    if (copyMode === "rich") {
      showToast(fromVault
        ? `Copied X Article HTML${tableNote} — press Ctrl+V in X Articles`
        : `Copied formatted HTML${tableNote} — press Ctrl+V in X Articles`);
    } else if (copyMode === "plain") {
      showToast("Copied X Article text — press Ctrl+V in X Articles");
    } else {
      showToast("Opened X Articles composer");
    }
  }

  async function handoffXPromo(it, overrides = {}) {
    if (!it) return;
    let promoText = "";
    if (it.vaultPath) {
      try {
        const res = await apiGet(`/api/note?path=${encodeURIComponent(it.vaultPath)}`);
        promoText = splitXArticleAndPromo(res.content || "").promoText;
      } catch {
        promoText = "";
      }
    }
    if (!promoText) {
      const title = (overrides.title ?? it.title ?? "").trim();
      const subtitle = (overrides.subtitle ?? it.subtitle ?? "").trim();
      promoText = subtitle ? `${title}\n\n${subtitle}` : title;
    }
    const liveX = validWebUrl(overrides.xUrl ?? it.xUrl);
    const fullCopy = liveX && !promoText.includes(liveX) ? `${promoText}\n\n${liveX}` : promoText;
    await copyToClipboard(fullCopy);
    const intentUrl = liveX
      ? `https://x.com/intent/post?text=${encodeURIComponent(promoText)}&url=${encodeURIComponent(liveX)}`
      : `https://x.com/intent/post?text=${encodeURIComponent(promoText)}`;
    openExternal(intentUrl);
    showToast("Copied Companion X Promo Post & opened X composer");
  }

  async function adaptToXArticle(payload) {
    try {
      const res = await apiPost("/api/items/adapt-x", payload);
      showToast("Created X Article cross-post draft in 03_Outputs/X/Queue/");
      await refreshState(false);
      if (res.item?.id) {
        if (activeView !== "pipeline") {
          document.querySelector('.tab[data-view="pipeline"]')?.click();
        }
        openDrawer(res.item.id);
      }
    } catch (err) {
      showToast(err?.message || "Could not create X Article adaptation");
    }
  }

  async function publishXItem(itemId, xUrl = "", publishedDate = "") {
    try {
      const res = await apiPost("/api/items/publish-x", { id: itemId, xUrl, publishedDate });
      showToast(res.moved ? "Published X Article & moved to 03_Outputs/X/Published/" : "Marked X Article Published");
      await refreshState(false);
      return res;
    } catch (err) {
      showToast(err?.message || "Could not publish X Article");
      return null;
    }
  }

  function shareUrl(platform, post) {
    const u = encodeURIComponent(post.url || "");
    if (platform === "linkedin") return `https://www.linkedin.com/sharing/share-offsite/?url=${u}`;
    return `https://x.com/intent/post?text=${encodeURIComponent(post.title || "")}&url=${u}`;
  }

  // ---- Gemini Pro Filter & Preset Helpers ----
  function getScopeControls(scope) {
    if (scope === "brain") {
      return { search: "#brainSearch", source: "#brainSource", location: "#brainLocation", pillar: "#brainPillar", format: "#brainFormat" };
    }
    if (scope === "published") {
      return { search: "#pubSearch", channel: "#pubChannel", pillar: "#pubPillar", section: "#pubSection", format: "#pubFormat" };
    }
    return { search: "#pipeSearch", pillar: "#pipePillar", section: "#pipeSection", format: "#pipeFormat", location: "#pipeLocation", ndaa: "#pipeNdaa" };
  }

  function renderScopeView(scope) {
    if (scope === "brain") renderBrain();
    else if (scope === "published") renderPublished();
    else renderPipeline();
  }

  function applyFiltersToDom(scope, filters) {
    const ctrls = getScopeControls(scope);
    const f = filters || {};
    for (const [k, sel] of Object.entries(ctrls)) {
      const el = $(sel);
      if (el) el.value = f[k] ?? "";
    }
    if (scope === "pipeline" && f.published === "published") {
      showPublishedInStudio = true;
      localStorage.setItem("bnleezPressShowPublished", "1");
    }
    if (scope === "pipeline" && f.stage === "completed") {
      showCompletedInStudio = true;
    }
  }

  function readCurrentScopeFilters(scope) {
    const ctrls = getScopeControls(scope);
    const gs = geminiState[scope];
    const f = { ...(gs.filters || {}) };
    for (const [k, sel] of Object.entries(ctrls)) {
      const el = $(sel);
      f[k] = el ? el.value : "";
    }
    return f;
  }

  function hasAnyFilterActive(scope) {
    const gs = geminiState[scope];
    const f = readCurrentScopeFilters(scope);
    const anyVal = Object.values(f).some((v) => v !== "" && v !== null && v !== undefined);
    return anyVal || gs.useSemanticIds || Boolean(gs.summary) || Boolean(gs.error) || Boolean(gs.activePresetId);
  }

  function matchesAdvancedFilters(scope, item) {
    const gs = geminiState[scope];
    const f = gs.filters || {};
    if (scope === "pipeline") {
      if (f.stage && item.stage !== f.stage) return false;
      if (f.workflow && (item.workflow || "write-first") !== f.workflow) return false;
      if (f.queueGroup && (item.queueGroup || "Active") !== f.queueGroup) return false;
      const wc = Number(item.wordCount || 0);
      if (f.minWords !== null && f.minWords !== undefined && wc < Number(f.minWords)) return false;
      if (f.maxWords !== null && f.maxWords !== undefined && wc > Number(f.maxWords)) return false;
      if (f.scheduled === "scheduled" && !(item.targetDate || item.stage === "scheduled")) return false;
      if (f.scheduled === "unscheduled" && (item.targetDate || item.stage === "scheduled" || item.stage === "published" || item.stage === "completed")) return false;
      if (f.published === "published" && item.stage !== "published") return false;
      if (f.published === "unpublished" && (item.stage === "published" || (item.stage === "completed" && f.stage !== "completed"))) return false;
      if (f.hasVaultDraft === true && !item.vaultPath) return false;
      if (f.hasVaultDraft === false && item.vaultPath) return false;
    } else if (scope === "brain") {
      const wc = Number(item.wordCount || 0);
      if (f.minWords !== null && f.minWords !== undefined && wc < Number(f.minWords)) return false;
      if (f.maxWords !== null && f.maxWords !== undefined && wc > Number(f.maxWords)) return false;
    } else if (scope === "published") {
      const shares = item.shares || {};
      if (f.unsharedOn === "linkedin" && shares.linkedin) return false;
      if (f.unsharedOn === "x" && shares.x) return false;
      if (f.unsharedOn === "any" && shares.linkedin && shares.x) return false;
    }
    if (gs.useSemanticIds) {
      if (!gs.matchedIds.includes(item.id)) return false;
    }
    return true;
  }

  function rankByGemini(scope, list) {
    const gs = geminiState[scope];
    if (!gs.useSemanticIds || !gs.matchedIds.length) return list;
    const rank = new Map(gs.matchedIds.map((id, idx) => [id, idx]));
    return [...list].sort((a, b) => (rank.get(a.id) ?? 9999) - (rank.get(b.id) ?? 9999));
  }

  function geminiReasonPill(scope, itemId) {
    const reason = geminiState[scope]?.reasons?.[itemId];
    if (!reason) return "";
    return `<span class="pill pill-gemini" title="Gemini Pro match reason">✦ ${esc(reason)}</span>`;
  }

  function renderGeminiUiForScope(scope) {
    const gs = geminiState[scope];
    const clearBtn = document.querySelector(`[data-gem-clear="${scope}"]`);
    const runBtn = document.querySelector(`[data-gem-run="${scope}"]`);
    if (clearBtn) clearBtn.classList.toggle("hidden", !hasAnyFilterActive(scope));
    if (runBtn) {
      runBtn.disabled = gs.loading;
      runBtn.textContent = gs.loading ? "✦ Thinking…" : "✦ Tailor Filters";
    }

    // Meta row (error OR summary + removable advanced chips)
    const metaEl = $(`#gemMeta-${scope}`);
    if (metaEl) {
      if (gs.error) {
        metaEl.classList.remove("hidden");
        metaEl.classList.add("gemini-meta-error");
        metaEl.innerHTML = `
          <span>✦ ${esc(gs.error)}</span>
          <button type="button" class="btn btn-ghost btn-sm" id="btnGemOpenSettings-${scope}">Configure Gemini Pro →</button>
        `;
        metaEl.querySelector(`#btnGemOpenSettings-${scope}`)?.addEventListener("click", () => {
          document.querySelector('.tab[data-view="taxonomy"]')?.click();
        });
      } else {
        metaEl.classList.remove("gemini-meta-error");
        const f = gs.filters || {};
        const chips = [];
        if (f.stage) chips.push({ key: "stage", label: `Stage: ${f.stage}` });
        if (f.workflow) chips.push({ key: "workflow", label: `Workflow: ${f.workflow}` });
        if (f.queueGroup) chips.push({ key: "queueGroup", label: `Folder: ${f.queueGroup}` });
        if (f.minWords !== null && f.minWords !== undefined) chips.push({ key: "minWords", label: `≥ ${f.minWords}w` });
        if (f.maxWords !== null && f.maxWords !== undefined) chips.push({ key: "maxWords", label: `≤ ${f.maxWords}w` });
        if (f.scheduled) chips.push({ key: "scheduled", label: f.scheduled === "scheduled" ? "Scheduled" : "Unscheduled" });
        if (f.published) chips.push({ key: "published", label: f.published === "published" ? "Published only" : "Unpublished only" });
        if (f.unsharedOn) chips.push({ key: "unsharedOn", label: f.unsharedOn === "any" ? "Needs LI or X share" : `Not shared on ${f.unsharedOn === "linkedin" ? "LinkedIn" : "X"}` });
        if (f.hasVaultDraft === true) chips.push({ key: "hasVaultDraft", label: "Has Vault .md" });
        if (f.hasVaultDraft === false) chips.push({ key: "hasVaultDraft", label: "Card only" });
        if (gs.useSemanticIds) chips.push({ key: "__semantic", label: `Semantic match (${gs.matchedIds.length})` });

        if (gs.summary || chips.length > 0) {
          metaEl.classList.remove("hidden");
          const badge = gs.model ? `<span class="pill pill-gemini">${esc(gs.model)}</span>` : "";
          metaEl.innerHTML = `
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
              ${badge}
              <span>${esc(gs.summary || "Custom filter active")}</span>
            </div>
            <div class="gemini-chips">
              ${chips.map((c) => `<span class="gemini-chip">${esc(c.label)} <button type="button" data-drop-chip="${esc(c.key)}" title="Remove filter">✕</button></span>`).join("")}
            </div>
          `;
          metaEl.querySelectorAll("[data-drop-chip]").forEach((btn) => {
            btn.addEventListener("click", () => {
              const k = btn.dataset.dropChip;
              if (k === "__semantic") {
                gs.useSemanticIds = false;
                gs.matchedIds = [];
                gs.reasons = {};
              } else if (gs.filters) {
                gs.filters[k] = (k === "minWords" || k === "maxWords" || k === "hasVaultDraft") ? null : "";
              }
              renderScopeView(scope);
            });
          });
        } else {
          metaEl.classList.add("hidden");
          metaEl.innerHTML = "";
        }
      }
    }

    // Preset chips strip
    const presetEl = $(`#presetBar-${scope}`);
    if (presetEl) {
      const presets = (state?.filterPresets || []).filter((p) => p.scope === scope);
      if (presets.length > 0) {
        presetEl.classList.remove("hidden");
        presetEl.innerHTML = `<span class="preset-label">Presets:</span>` + presets.map((p) => `
          <span class="preset-chip ${gs.activePresetId === p.id ? "active" : ""}" data-apply-preset="${esc(p.id)}" title="${esc(p.summary || p.query || p.name)}">
            <span>${esc(p.name)}</span>
            <button type="button" class="preset-del" data-del-preset="${esc(p.id)}" title="Delete preset">✕</button>
          </span>
        `).join("");
        presetEl.querySelectorAll("[data-apply-preset]").forEach((chip) => {
          chip.addEventListener("click", (e) => {
            if (e.target.closest("[data-del-preset]")) return;
            const p = presets.find((x) => x.id === chip.dataset.applyPreset);
            if (!p) return;
            gs.error = "";
            gs.activePresetId = p.id;
            gs.query = p.query || "";
            gs.summary = p.summary || `Preset: ${p.name}`;
            gs.suggestedPresetName = p.name;
            gs.model = "";
            gs.backend = "";
            gs.useSemanticIds = false;
            gs.matchedIds = [];
            gs.reasons = {};
            gs.filters = { ...(p.filters || {}) };
            const inp = $(`#gemInput-${scope}`);
            if (inp) inp.value = p.query || "";
            applyFiltersToDom(scope, gs.filters);
            renderScopeView(scope);
          });
        });
        presetEl.querySelectorAll("[data-del-preset]").forEach((btn) => {
          btn.addEventListener("click", async (e) => {
            e.stopPropagation();
            const pid = btn.dataset.delPreset;
            try {
              await apiPost("/api/presets/delete", { id: pid });
              if (gs.activePresetId === pid) gs.activePresetId = "";
              showToast("Deleted filter preset");
              await refreshState(false);
            } catch {
              showToast("Could not delete preset");
            }
          });
        });
      } else {
        presetEl.classList.add("hidden");
        presetEl.innerHTML = "";
      }
    }
  }

  async function runGeminiFilter(scope) {
    const inp = $(`#gemInput-${scope}`);
    const query = (inp?.value || "").trim();
    if (!query) {
      showToast("Type what you want Gemini Pro to filter first");
      inp?.focus();
      return;
    }
    const gs = geminiState[scope];
    gs.loading = true;
    gs.error = "";
    gs.activePresetId = "";
    renderGeminiUiForScope(scope);
    try {
      const res = await apiPost("/api/gemini/filter", { scope, query });
      gs.loading = false;
      gs.query = res.query || query;
      gs.summary = res.summary || "";
      gs.suggestedPresetName = res.suggestedPresetName || "";
      gs.model = res.model || "";
      gs.backend = res.backend || "";
      gs.filters = res.filters || {};
      gs.useSemanticIds = Boolean(res.useSemanticIds);
      gs.matchedIds = Array.isArray(res.matchedIds) ? res.matchedIds : [];
      gs.reasons = res.reasons || {};
      applyFiltersToDom(scope, gs.filters);
      renderScopeView(scope);
      showToast(`Gemini Pro tailored ${scope} filters`);
    } catch (err) {
      gs.loading = false;
      gs.error = err?.message || "Gemini Pro filter request failed";
      renderGeminiUiForScope(scope);
      showToast(gs.error);
    }
  }

  function clearGeminiScope(scope) {
    geminiState[scope] = emptyGeminiScope();
    const inp = $(`#gemInput-${scope}`);
    if (inp) inp.value = "";
    applyFiltersToDom(scope, {});
    renderScopeView(scope);
  }

  async function saveCurrentPreset(scope) {
    const gs = geminiState[scope];
    const filters = readCurrentScopeFilters(scope);
    const defaultName = gs.suggestedPresetName || ($(`#gemInput-${scope}`)?.value || "").trim().slice(0, 36) || "Custom Filter";
    const name = window.prompt("Name for this reusable filter preset:", defaultName);
    if (!name || !name.trim()) return;
    try {
      const res = await apiPost("/api/presets/save", {
        name: name.trim(),
        scope,
        query: ($(`#gemInput-${scope}`)?.value || gs.query || "").trim(),
        summary: gs.summary || `Saved ${scope} filter preset`,
        filters,
      });
      if (res.preset?.id) gs.activePresetId = res.preset.id;
      showToast(`Saved preset "${name.trim()}"`);
      await refreshState(false);
    } catch {
      showToast("Could not save filter preset");
    }
  }

  // ---- Populate dynamic select dropdowns ----
  function lensLabel() {
    return state?.lensLabel || "Editorial Lens";
  }

  function populateFilterSelects() {
    const pillars = state.pillars || [];
    const sections = state.sections || [];
    const sources = state.brain?.sources || [];
    const lenses = state.ndaaStages || [];

    const fill = (id, items, allLabel) => {
      const el = $(id);
      if (!el) return;
      const prev = el.value;
      el.innerHTML = `<option value="">${allLabel}</option>` +
        items.map((x) => `<option value="${esc(x)}">${esc(x)}</option>`).join("");
      if (items.includes(prev)) el.value = prev;
    };

    fill("#pipePillar", pillars.map((p) => p.name), "All Pillars");
    fill("#pipeSection", sections.map((s) => s.name), "All Sections");
    fill("#pipeNdaa", lenses, `All ${esc(lensLabel())}`);
    fill("#brainPillar", pillars.map((p) => p.name), "All Pillars");
    fill("#brainSource", sources, "All Vault Folders");
    fill("#pubPillar", pillars.map((p) => p.name), "All Pillars");
    fill("#pubSection", sections.map((s) => s.name), "All Sections");

    const newPillar = $("#newPillar");
    const newSection = $("#newSection");
    const newNdaa = $("#newNdaa");
    const newLensLbl = $("#newLensLabel");
    if (newLensLbl) newLensLbl.textContent = lensLabel();
    if (newPillar) {
      newPillar.innerHTML = pillars.map((p) => `<option value="${esc(p.name)}">${esc(p.name)}</option>`).join("");
    }
    if (newSection) {
      newSection.innerHTML = sections.map((s) => `<option value="${esc(s.name)}">${esc(s.name)}</option>`).join("");
    }
    if (newNdaa) {
      newNdaa.innerHTML = `<option value="">None</option>` +
        lenses.map((l) => `<option value="${esc(l)}">${esc(l)}</option>`).join("");
    }
  }

  // ---- KPI Ribbon ----
  function renderKpis() {
    const items = state.items || [];
    const activeCount = items.filter((i) => i.stage !== "published" && i.stage !== "completed").length;
    const trackedPublishedCount = items.filter((i) => i.stage === "published").length;
    const completedCount = items.filter((i) => i.stage === "completed").length;
    const readyCount = items.filter((i) => i.stage === "ready" || i.stage === "scheduled").length;
    const xActiveCount = state.x?.activeDrafts || 0;
    const xPublishedCount = state.x?.totalPublished || 0;
    const ideaCount = state.brain?.suggestions?.length || 0;
    const totalPub = (state.substack?.totalPublished || 0) + xPublishedCount;
    const daysSince = state.substack?.daysSinceLast;
    const daysText = daysSince === null || daysSince === undefined
      ? "—"
      : (daysSince === 0 ? "Published today" : `${daysSince}d since last post`);

    const pillarChips = (state.pillars || []).map((p) => {
      const cnt = state.analytics?.recent30dPillars?.[p.name] || 0;
      return `<div class="kpi-chip" title="Published in last 30 days (Substack + X)">
        <span class="kpi-dot" style="background:${esc(safeColor(p.color))}"></span>
        <span class="kpi-lbl">${esc(p.name)}</span>
        <strong>${cnt}</strong>
      </div>`;
    }).join("");

    $("#badgePipeline").textContent = activeCount;
    $("#badgeBrain").textContent = ideaCount;
    $("#badgePublished").textContent = totalPub;

    $("#kpiRibbon").innerHTML = `
      <div class="kpi-chip">
        <span class="kpi-dot" style="background:var(--accent)"></span>
        <span class="kpi-lbl">In Pipeline</span>
        <strong>${activeCount}</strong>
      </div>
      <div class="kpi-chip" title="X Articles in 03_Outputs/X/ (${xActiveCount} active · ${xPublishedCount} published)">
        <span class="kpi-dot" style="background:#f1f5f9"></span>
        <span class="kpi-lbl">𝕏 Articles</span>
        <strong>${xActiveCount} / ${xPublishedCount}</strong>
      </div>
      <div class="kpi-chip">
        <span class="kpi-dot" style="background:var(--warn)"></span>
        <span class="kpi-lbl">Ready / Scheduled</span>
        <strong>${readyCount}</strong>
      </div>
      <div class="kpi-chip" title="Tracked vault drafts marked Published (Substack &amp; X)">
        <span class="kpi-dot" style="background:var(--ok)"></span>
        <span class="kpi-lbl">Published (Studio)</span>
        <strong>${trackedPublishedCount}</strong>
      </div>
      <div class="kpi-chip" title="Vault Markdown files marked Completed off-platform">
        <span class="kpi-dot" style="background:var(--done)"></span>
        <span class="kpi-lbl">Completed</span>
        <strong>${completedCount}</strong>
      </div>
      <div class="kpi-chip">
        <span class="kpi-dot" style="background:var(--ok)"></span>
        <span class="kpi-lbl">Cadence</span>
        <strong>${esc(daysText)}</strong>
      </div>
      <div class="kpi-spacer"></div>
      <span class="muted" style="font-size:11px;font-weight:600;">30D PILLARS:</span>
      ${pillarChips}
    `;
  }

  // ---- Date & Week Helpers ----
  function isoLocalDate(dt) {
    const y = dt.getFullYear();
    const m = String(dt.getMonth() + 1).padStart(2, "0");
    const d = String(dt.getDate()).padStart(2, "0");
    return `${y}-${m}-${d}`;
  }

  function parseIsoDate(iso) {
    if (!iso || !/^\d{4}-\d{2}-\d{2}/.test(iso)) return null;
    const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
    return new Date(y, m - 1, d);
  }

  function startOfWeekMonday(dt) {
    const copy = new Date(dt.getFullYear(), dt.getMonth(), dt.getDate());
    const day = copy.getDay(); // 0=Sun..6=Sat
    const diff = day === 0 ? -6 : 1 - day;
    copy.setDate(copy.getDate() + diff);
    return copy;
  }

  function addDays(dt, n) {
    const copy = new Date(dt.getFullYear(), dt.getMonth(), dt.getDate());
    copy.setDate(copy.getDate() + n);
    return copy;
  }

  function buildFiveWeeks(offsetWeeks = 0) {
    const baseMon = addDays(startOfWeekMonday(new Date()), offsetWeeks * 7);
    const weeks = [];
    for (let i = 0; i < 5; i++) {
      const start = addDays(baseMon, i * 7);
      const end = addDays(start, 6);
      const mid = addDays(start, 2); // Wednesday default target slot
      const rel = offsetWeeks + i;
      let label = `+${rel} Weeks`;
      if (rel === 0) label = "This Week";
      else if (rel === 1) label = "Next Week";
      else if (rel === -1) label = "Last Week";
      else if (rel < -1) label = `${Math.abs(rel)}w Ago`;
      const fmt = (d) => d.toLocaleDateString("en-US", { month: "short", day: "numeric" });
      weeks.push({
        startIso: isoLocalDate(start),
        endIso: isoLocalDate(end),
        defaultIso: isoLocalDate(mid),
        label,
        range: `${fmt(start)} – ${fmt(end)}`,
        isCurrent: rel === 0,
      });
    }
    return weeks;
  }

  function renderSpinoffPills(it) {
    const sp = it.spinoffs || {};
    return `<div class="spinoff-row">` + SPINOFFS.map((s) => {
      const done = !!sp[s.key];
      return `<button type="button" class="spinoff-pill ${done ? "done" : ""}" data-spinoff-id="${esc(it.id)}" data-spinoff-key="${esc(s.key)}" title="Toggle ${esc(s.label)} spin-off">${done ? "✓ " : ""}${esc(s.label)}</button>`;
    }).join("") + `</div>`;
  }

  async function toggleSpinoff(itemId, key) {
    const it = (state.items || []).find((x) => x.id === itemId);
    if (!it) return;
    const next = { ...(it.spinoffs || {}) };
    next[key] = !next[key];
    try {
      await apiPost("/api/items/update", { id: itemId, spinoffs: next });
      await refreshState(false);
    } catch {
      showToast("Failed to update spin-off");
    }
  }

  async function updateItemTargetDate(itemId, isoDate) {
    try {
      await apiPost("/api/items/update", { id: itemId, targetDate: isoDate });
      showToast(isoDate ? `Scheduled for ${shortDate(isoDate)}` : "Cleared target date");
      await refreshState(false);
    } catch {
      showToast("Failed to update target date");
    }
  }

  // ---- VIEW 1: Studio (Calendar + Anchor Packs + 3-State Queue + Optional Kanban) ----
  function renderPipeline() {
    $$(".mode-btn").forEach((b) => b.classList.toggle("active", b.dataset.pipeMode === pipeMode));

    const q = ($("#pipeSearch").value || "").trim().toLowerCase();
    const fPillar = $("#pipePillar").value;
    const fSection = $("#pipeSection").value;
    const fFormat = $("#pipeFormat").value;
    const fLocation = $("#pipeLocation")?.value || "";
    const fNdaa = $("#pipeNdaa").value;

    // Optional live Substack drafts strip
    const liveDrafts = state.substack?.liveDrafts || [];
    const strip = $("#liveDraftsStrip");
    if (liveDrafts.length > 0) {
      strip.classList.remove("hidden");
      strip.innerHTML = `<span class="muted" style="font-size:11px;font-weight:700;white-space:nowrap;">LIVE SUBSTACK DRAFTS (${liveDrafts.length}):</span>` +
        liveDrafts.slice(0, 8).map((d) =>
          `<button class="live-draft-pill" data-open="${esc(d.url)}">
            <span class="pill pill-format-${esc(d.kind || "article")}">${esc(d.kind || "draft")}</span>
            <span>${esc(d.title || "Untitled")}</span>
            <span class="muted">${esc(shortDate(d.updated))}</span>
          </button>`
        ).join("");
      strip.querySelectorAll("[data-open]").forEach((btn) => {
        btn.addEventListener("click", () => openExternal(btn.dataset.open));
      });
    } else {
      strip.classList.add("hidden");
    }

    const filtered = rankByGemini("pipeline", (state.items || []).filter((it) => {
      if (fPillar && it.pillar !== fPillar) return false;
      if (fSection && it.section !== fSection) return false;
      if (fFormat && it.format !== fFormat) return false;
      if (fLocation && itemLocation(it) !== fLocation) return false;
      if (fNdaa && it.ndaa !== fNdaa) return false;
      if (q) {
        const hay = `${it.title} ${it.subtitle} ${it.notes} ${it.pillar} ${it.section} ${itemLocation(it)} ${it.completedDestination || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      if (!matchesAdvancedFilters("pipeline", it)) return false;
      return true;
    }));

    renderGeminiUiForScope("pipeline");

    const filteredPub = fLocation === "non-substack"
      ? []
      : (state.published || []).filter((p) => {
        if (fLocation === "substack" && (p.channel || "substack") !== "substack") return false;
        if (fLocation === "x" && (p.channel || "substack") !== "x") return false;
        if (fPillar && p.pillar !== fPillar) return false;
        if (fSection && p.section !== fSection) return false;
        if (fFormat && p.format !== fFormat) return false;
        if (fNdaa && p.ndaa !== fNdaa) return false;
        if (q && !`${p.title} ${p.subtitle} ${p.pillar} ${p.section} ${p.channel || ""}`.toLowerCase().includes(q)) return false;
        return true;
      });

    const workspace = $("#studioWorkspace");
    const board = $("#kanbanBoard");

    const activeItems = filtered.filter((it) => it.stage !== "published" && it.stage !== "completed");
    const publishedItems = filtered
      .filter((it) => it.stage === "published")
      .sort((a, z) => (publishedDateOf(z) || "").localeCompare(publishedDateOf(a) || ""));
    const completedItems = filtered
      .filter((it) => it.stage === "completed")
      .sort((a, z) => (completedDateOf(z) || "").localeCompare(completedDateOf(a) || ""));

    // Update Show Published & Show Completed toggle buttons in Studio filter bar
    const toggleBtn = $("#btnTogglePublished");
    const pubCountEl = $("#pipePublishedCount");
    if (pubCountEl) pubCountEl.textContent = publishedItems.length;
    if (toggleBtn) {
      toggleBtn.classList.toggle("hidden", pipeMode === "kanban");
      toggleBtn.classList.toggle("active", showPublishedInStudio);
    }
    const toggleCompBtn = $("#btnToggleCompleted");
    const compCountEl = $("#pipeCompletedCount");
    if (compCountEl) compCountEl.textContent = completedItems.length;
    if (toggleCompBtn) {
      toggleCompBtn.classList.toggle("hidden", pipeMode === "kanban");
      toggleCompBtn.classList.toggle("active", showCompletedInStudio);
    }

    // Render Live Match reconciliation banner when unpublished drafts match live Substack posts
    const pendingMatches = activeItems.filter((it) => it.matchedPublished);
    const matchBanner = $("#liveMatchBanner");
    if (matchBanner) {
      if (pendingMatches.length > 0) {
        matchBanner.classList.remove("hidden");
        matchBanner.innerHTML = `
          <div class="live-match-items">
            <span style="color:var(--ok);font-weight:700;">✦ Live on Substack (${pendingMatches.length}):</span>
            ${pendingMatches.map((it) => {
              const mp = it.matchedPublished;
              return `<span class="live-match-chip">
                <span>${esc(it.title)}</span>
                ${mp.date ? `<span class="muted">${esc(shortDate(mp.date))}</span>` : ""}
                ${mp.url ? `<button type="button" class="card-mini-btn" data-open-match-url="${esc(mp.url)}" title="Inspect live post: ${esc(mp.title)}">Live ↗</button>` : ""}
                <button type="button" class="card-mini-btn card-mini-btn-ok" data-reconcile-one="${esc(it.id)}" title="Mark Published & sync vault">Mark Published ✓</button>
              </span>`;
            }).join("")}
          </div>
          ${pendingMatches.length > 1 ? `<button type="button" class="btn btn-sm card-mini-btn-ok" id="btnReconcileAll">Mark All Published ✓</button>` : ""}
        `;
        matchBanner.querySelectorAll("[data-open-match-url]").forEach((btn) => {
          btn.addEventListener("click", () => openExternal(btn.dataset.openMatchUrl));
        });
        matchBanner.querySelectorAll("[data-reconcile-one]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const it = pendingMatches.find((x) => x.id === btn.dataset.reconcileOne);
            if (!it?.matchedPublished) return;
            reconcileItems([{ id: it.id, url: it.matchedPublished.url, date: it.matchedPublished.date }]);
          });
        });
        matchBanner.querySelector("#btnReconcileAll")?.addEventListener("click", () => {
          reconcileItems(pendingMatches.map((it) => ({
            id: it.id,
            url: it.matchedPublished.url,
            date: it.matchedPublished.date,
          })));
        });
      } else {
        matchBanner.classList.add("hidden");
        matchBanner.innerHTML = "";
      }
    }

    if (pipeMode === "kanban") {
      workspace.classList.add("hidden");
      board.classList.remove("hidden");
      renderKanbanBoard(filtered, filteredPub);
      return;
    }

    board.classList.add("hidden");
    workspace.classList.remove("hidden");

    const htmlParts = [];
    if (pipeMode === "calendar") {
      htmlParts.push(renderCalendarHtml(activeItems, publishedItems, filteredPub));
    }
    htmlParts.push(renderQueueHtml(activeItems, pipeMode === "queue"));
    if (showPublishedInStudio && publishedItems.length > 0) {
      htmlParts.push(renderPublishedShelfHtml(publishedItems));
    }
    if (showCompletedInStudio) {
      htmlParts.push(renderCompletedShelfHtml(completedItems));
    }
    workspace.innerHTML = htmlParts.join("");
    bindStudioWorkspaceEvents(workspace);
  }

  function renderCalendarHtml(activeItems, publishedItems, filteredPub) {
    const weeks = buildFiveWeeks(weekOffset);
    const thisWeekStart = isoLocalDate(startOfWeekMonday(new Date()));
    const thisWeekMid = isoLocalDate(addDays(startOfWeekMonday(new Date()), 2));

    const overdue = activeItems.filter((it) => it.targetDate && it.targetDate.slice(0, 10) < thisWeekStart);
    const overdueHtml = overdue.length > 0 ? `
      <div class="overdue-strip">
        <div class="overdue-items">
          <span style="color:var(--warn);font-weight:700;">Needs Rescheduling (${overdue.length}):</span>
          ${overdue.map((it) => `
            <span class="overdue-chip">
              <span>${esc(it.title)}</span>
              <span class="muted">${esc(shortDate(it.targetDate))}</span>
              <button type="button" class="card-mini-btn card-mini-btn-accent" data-set-date="${esc(it.id)}" data-date-val="${esc(thisWeekMid)}" title="Move target date to This Week">This Week</button>
            </span>
          `).join("")}
        </div>
      </div>` : "";

    const colsHtml = weeks.map((wk) => {
      const wkItems = activeItems.filter((it) => {
        const d = (it.targetDate || "").slice(0, 10);
        return d && d >= wk.startIso && d <= wk.endIso;
      });
      const wkTrackedPub = showPublishedInStudio ? publishedItems.filter((it) => {
        const d = publishedDateOf(it) || (it.targetDate || "").slice(0, 10);
        return d && d >= wk.startIso && d <= wk.endIso;
      }) : [];
      const trackedUrls = new Set(wkTrackedPub.map((it) => canonUrlClient(liveUrlOf(it))).filter(Boolean));
      const wkPub = filteredPub.filter((p) => {
        const d = (p.date || "").slice(0, 10);
        if (!d || d < wk.startIso || d > wk.endIso) return false;
        const cu = canonUrlClient(p.url);
        if (cu && trackedUrls.has(cu)) return false;
        return true;
      }).slice(0, 4);

      const plannedHtml = wkItems.map((it) => {
        const pCol = pillarColor(it.pillar);
        const stMeta = STAGE_META[it.stage] || { label: it.stage, dot: "#89b4fa" };
        const loc = itemLocation(it);
        const isNonSub = loc === "non-substack";
        const isX = loc === "x";
        const linkedUrl = isX ? validWebUrl(it.xUrl) : validWebUrl(it.substackUrl);
        const mp = (isNonSub || isX) ? null : it.matchedPublished;
        const composeBtn = isNonSub
          ? ""
          : (isX
            ? `<button type="button" class="card-mini-btn ${linkedUrl ? "card-mini-btn-accent" : ""}" data-handoff-x-id="${esc(it.id)}" title="Copy X Article HTML (promo stripped, tables converted) &amp; open X">X ↗</button>`
            : `<button type="button" class="card-mini-btn ${linkedUrl ? "card-mini-btn-accent" : ""}" data-handoff-id="${esc(it.id)}" title="Copy formatted HTML draft &amp; open Substack">Substack ↗</button>`);
        return `<article class="anchor-card" draggable="true" data-id="${esc(it.id)}" style="border-left-color:${esc(pCol)};">
          <div class="anchor-card-top">
            <span class="pill pill-format-${esc(it.format || "article")}">${esc(formatLabel(it.format || "article"))}</span>
            ${renderLocationPill(it)}
            ${mp
              ? `<span class="pill pill-live-match" title="Detected live on Substack (${esc(mp.reason || "match")})">Live · ${esc(shortDate(mp.date) || "Match")}</span>`
              : `<span class="pill pill-neutral" style="color:${esc(stMeta.dot)};border-color:${esc(stMeta.dot)}44;">${esc(stMeta.label)}</span>`}
          </div>
          <div class="anchor-card-title">${esc(it.title)}</div>
          <div class="anchor-card-meta">
            <span style="color:${esc(pCol)};font-weight:600;">${esc(it.pillar)}</span>
            ${it.targetDate ? `<span>· ${esc(shortDate(it.targetDate))}</span>` : ""}
            ${it.ndaa ? `<span>· ${esc(it.ndaa)}</span>` : ""}
          </div>
          ${geminiReasonPill("pipeline", it.id)}
          ${isNonSub ? "" : renderSpinoffPills(it)}
          <div class="card-footer">
            <span>${it.vaultPath ? (isNonSub ? "📘 Permanent" : "📄 Vault") : "💡 Draft"}${it.wordCount ? ` · ${it.wordCount}w` : ""}</span>
            <div style="display:flex;gap:4px;">
              ${mp ? `<button type="button" class="card-mini-btn card-mini-btn-ok" data-reconcile-card="${esc(it.id)}" title="Mark Published on Substack">Publish ✓</button>` : ""}
              ${it.vaultPath ? `<button type="button" class="card-mini-btn" data-open-vault="${esc(it.vaultPath)}" title="Open note in Write">Write ↗</button>` : ""}
              ${composeBtn}
            </div>
          </div>
        </article>`;
      }).join("");

      const trackedLiveHtml = wkTrackedPub.map((it) => {
        const pCol = pillarColor(it.pillar);
        const pubDate = publishedDateOf(it);
        const liveUrl = liveUrlOf(it);
        const isX = itemLocation(it) === "x";
        return `<article class="anchor-card anchor-card-live" data-id="${esc(it.id)}" style="border-left-color:var(--ok);">
          <div class="anchor-card-top">
            <span class="pill pill-format-${esc(it.format || "article")}">${esc(formatLabel(it.format || "article"))}</span>
            ${renderLocationPill(it)}
            <span class="pill pill-published">✓ Published${pubDate ? ` · ${esc(shortDate(pubDate))}` : ""}</span>
          </div>
          <div class="anchor-card-title">${esc(it.title)}</div>
          <div class="anchor-card-meta">
            <span style="color:${esc(pCol)};font-weight:600;">${esc(it.pillar)}</span>
            ${it.ndaa ? `<span>· ${esc(it.ndaa)}</span>` : ""}
          </div>
          ${renderSpinoffPills(it)}
          <div class="card-footer">
            <span>${it.vaultPath ? "📄 Vault" : "✓ Live"}</span>
            <div style="display:flex;gap:4px;">
              ${it.vaultPath ? `<button type="button" class="card-mini-btn" data-open-vault="${esc(it.vaultPath)}" title="Open draft in Write">Write ↗</button>` : ""}
              ${liveUrl ? `<button type="button" class="card-mini-btn card-mini-btn-ok" data-open-url="${esc(liveUrl)}" title="Open live post">${isX ? "Live X ↗" : "Live ↗"}</button>` : ""}
            </div>
          </div>
        </article>`;
      }).join("");

      const liveHtml = wkPub.map((p) => {
        const pCol = pillarColor(p.pillar);
        const isX = (p.channel || "substack") === "x";
        return `<article class="anchor-card anchor-card-live" ${p.url ? `data-open-live="${esc(p.url)}"` : (p.vaultPath ? `data-open-vault="${esc(p.vaultPath)}"` : "")} style="border-left-color:${esc(pCol)};">
          <div class="anchor-card-top">
            <span class="pill pill-format-${esc(p.format)}">${esc(formatLabel(p.format))}</span>
            ${isX ? `<span class="pill pill-loc-x">𝕏</span>` : ""}
            <span class="pill pill-published">✓ Live · ${esc(shortDate(p.date))}</span>
          </div>
          <div class="anchor-card-title">${esc(p.title)}</div>
          <div class="anchor-card-meta">
            <span style="color:${esc(pCol)};font-weight:600;">${esc(p.pillar)}</span>
            <span>· ${esc(p.section)}</span>
          </div>
        </article>`;
      }).join("");

      const bodyHtml = (plannedHtml + trackedLiveHtml + liveHtml) || `
        <div class="week-empty">
          <span>Open flagship slot</span>
          <button type="button" class="btn btn-ghost btn-sm" data-plan-week="${esc(wk.defaultIso)}">+ Plan Week</button>
        </div>`;

      return `<div class="week-col ${wk.isCurrent ? "week-current" : ""}" data-week-drop="${esc(wk.defaultIso)}">
        <div class="week-col-header">
          <div>
            <div class="week-label">${esc(wk.label)}</div>
            <div class="week-range">${esc(wk.range)}</div>
          </div>
          <button type="button" class="card-mini-btn" data-plan-week="${esc(wk.defaultIso)}" title="Schedule a new piece in this week">+</button>
        </div>
        <div class="week-cards">${bodyHtml}</div>
      </div>`;
    }).join("");

    return `<section class="studio-section">
      <div class="studio-section-header">
        <div>
          <div class="studio-section-title">
            <span>Weekly Cadence &amp; Anchor Packs</span>
            <span class="studio-section-sub">Drag any draft onto a week · click spin-off pills to track Note, Podcast, Video &amp; Syndication</span>
          </div>
        </div>
        <div style="display:flex;gap:6px;align-items:center;">
          <button type="button" class="btn btn-ghost btn-sm" id="btnWeekPrev">‹ Prev</button>
          <button type="button" class="btn btn-ghost btn-sm" id="btnWeekToday" ${weekOffset === 0 ? "disabled" : ""}>This Week</button>
          <button type="button" class="btn btn-ghost btn-sm" id="btnWeekNext">Next ›</button>
        </div>
      </div>
      ${overdueHtml}
      <div class="week-grid">${colsHtml}</div>
    </section>`;
  }

  function renderQueueHtml(activeItems, isFullMode) {
    const bucketsHtml = QUEUE_BUCKETS.map((b) => {
      const bItems = activeItems
        .filter((it) => b.stages.includes(it.stage))
        .sort((a, z) => (a.targetDate || "9999-99-99").localeCompare(z.targetDate || "9999-99-99"));

      const wipWarn = b.wipLimit && bItems.length > b.wipLimit
        ? `<span class="queue-wip-warn" title="Keep active drafts focused (recommended 1–2)">WIP ${bItems.length}/${b.wipLimit}</span>`
        : `<span class="col-count">${bItems.length}</span>`;

      const rowsHtml = bItems.map((it) => {
        const pCol = pillarColor(it.pillar);
        const loc = itemLocation(it);
        const isNonSub = loc === "non-substack";
        const isX = loc === "x";
        const linkedUrl = isX ? validWebUrl(it.xUrl) : validWebUrl(it.substackUrl);

        let nextBtn = "";
        if (b.id === "next") {
          nextBtn = `<button type="button" class="card-mini-btn card-mini-btn-accent" data-advance="${esc(it.id)}" data-next="drafting" title="Move to Active Draft">Start →</button>`;
        } else if (b.id === "active") {
          nextBtn = isNonSub
            ? `<button type="button" class="card-mini-btn card-mini-btn-accent" data-advance="${esc(it.id)}" data-next="completed" title="Mark Completed">Done ✓</button>`
            : `<button type="button" class="card-mini-btn card-mini-btn-accent" data-advance="${esc(it.id)}" data-next="scheduled" title="Move to Scheduled">Schedule →</button>`;
        } else if (b.id === "scheduled") {
          nextBtn = isNonSub
            ? `<button type="button" class="card-mini-btn card-mini-btn-accent" data-advance="${esc(it.id)}" data-next="completed" title="Mark Completed">Done ✓</button>`
            : (isX
              ? `<button type="button" class="card-mini-btn card-mini-btn-ok" data-publish-x="${esc(it.id)}" title="Mark Published &amp; move to 03_Outputs/X/Published/">Ship X ✓</button>`
              : `<button type="button" class="card-mini-btn card-mini-btn-accent" data-advance="${esc(it.id)}" data-next="published" title="Mark as Published">Ship ✓</button>`);
        }

        const showQueueGroup = it.queueGroup && !["Active", "Permanent Notes", "X Published"].includes(it.queueGroup);
        const handoffBtn = isNonSub
          ? ""
          : (isX
            ? `<button type="button" class="card-mini-btn ${linkedUrl ? "card-mini-btn-accent" : ""}" data-handoff-x-id="${esc(it.id)}" title="Copy X Article HTML &amp; open X composer">X ↗</button>`
            : `<button type="button" class="card-mini-btn ${linkedUrl ? "card-mini-btn-accent" : ""}" data-handoff-id="${esc(it.id)}" title="Copy formatted HTML draft &amp; open Substack">Substack ↗</button>`);
        return `<article class="queue-row" draggable="true" data-id="${esc(it.id)}" style="border-left-color:${esc(pCol)};">
          <div class="queue-row-main">
            <div class="queue-row-head">
              <span class="pill pill-format-${esc(it.format || "article")}">${esc(formatLabel(it.format || "article"))}</span>
              ${renderLocationPill(it)}
              ${isX && it.workflow === "cross-post" ? `<span class="pill pill-neutral" title="Adapted from Substack">Cross-Post</span>` : ""}
              <span class="pill pill-neutral" style="border-color:${esc(pCol)}44;color:${esc(pCol)}">${esc(it.pillar)}</span>
              ${it.ndaa ? `<span class="pill pill-ndaa">${esc(it.ndaa)}</span>` : ""}
              ${showQueueGroup ? `<span class="pill pill-neutral" title="Staged in ${esc(it.vaultPath || "")}">${esc(it.queueGroup)}</span>` : ""}
              ${it.stage === "ready" ? `<span class="pill" style="background:var(--warn-soft);color:var(--warn);">Ready</span>` : ""}
              ${!isNonSub && !isX && it.matchedPublished ? `<span class="pill pill-live-match" title="Live post detected on Substack (${esc(it.matchedPublished.reason || "match")})">Live on Substack${it.matchedPublished.date ? ` · ${esc(shortDate(it.matchedPublished.date))}` : ""} ✓</span>` : ""}
              ${geminiReasonPill("pipeline", it.id)}
            </div>
            <div class="queue-row-title">${esc(it.title)}</div>
            ${isNonSub ? "" : renderSpinoffPills(it)}
          </div>
          <div class="queue-row-actions">
            <input type="date" class="queue-date-input" data-date-input="${esc(it.id)}" value="${esc(it.targetDate || "")}" title="Target date" />
            <div style="display:flex;gap:4px;align-items:center;">
              ${!isNonSub && !isX && it.matchedPublished ? `<button type="button" class="card-mini-btn card-mini-btn-ok" data-reconcile-card="${esc(it.id)}" title="Mark Published & link live Substack URL">Mark Published ✓</button>` : ""}
              ${it.vaultPath ? `<button type="button" class="card-mini-btn" data-open-vault="${esc(it.vaultPath)}" title="Open note in Write">Write ↗</button>` : ""}
              ${handoffBtn}
              ${nextBtn}
            </div>
          </div>
        </article>`;
      }).join("");

      return `<div class="queue-bucket" data-bucket-stage="${esc(b.dropStage)}">
        <div class="queue-bucket-header">
          <div class="queue-bucket-title">
            <span class="kpi-dot" style="background:${b.dot}"></span>
            <span>${esc(b.label)}</span>
          </div>
          ${wipWarn}
        </div>
        <div class="queue-list">${rowsHtml || `<div class="empty-state">${esc(b.emptyText)}</div>`}</div>
      </div>`;
    }).join("");

    return `<section class="studio-section">
      <div class="studio-section-header">
        <div class="studio-section-title">
          <span>Active Queue</span>
          <span class="studio-section-sub">3 focused states · Raw seeds stay in Open Brain Ideas · Published articles sync automatically from Substack</span>
        </div>
      </div>
      <div class="queue-grid ${isFullMode ? "queue-full" : ""}">${bucketsHtml}</div>
    </section>`;
  }

  function renderPublishedShelfHtml(publishedItems) {
    const cardsHtml = publishedItems.map((it) => {
      const pCol = pillarColor(it.pillar);
      const pubDate = publishedDateOf(it);
      const liveUrl = liveUrlOf(it);
      const isX = itemLocation(it) === "x";
      return `<article class="published-shelf-card" data-id="${esc(it.id)}">
        <div class="queue-row-head">
          <span class="pill pill-published" title="${it.autoPublished ? `Auto-synced from Substack (${esc(it.autoPublishedReason || "match")})` : `Published on ${isX ? "X Articles" : "Substack"}`}">✓ Published${pubDate ? ` · ${esc(shortDate(pubDate))}` : ""}</span>
          ${renderLocationPill(it)}
          <span class="pill pill-format-${esc(it.format || "article")}">${esc(formatLabel(it.format || "article"))}</span>
          <span class="pill pill-neutral" style="border-color:${esc(pCol)}44;color:${esc(pCol)}">${esc(it.pillar)}</span>
          ${it.ndaa ? `<span class="pill pill-ndaa">${esc(it.ndaa)}</span>` : ""}
        </div>
        <div class="queue-row-title">${esc(it.livePost?.title || it.title)}</div>
        ${renderSpinoffPills(it)}
        <div class="card-footer">
          <span>${it.vaultPath ? "📄 Vault" : "✓ Tracked"}${it.wordCount ? ` · ${it.wordCount}w` : ""}</span>
          <div style="display:flex;gap:4px;">
            ${it.vaultPath ? `<button type="button" class="card-mini-btn" data-open-vault="${esc(it.vaultPath)}" title="Open draft in Write">Write ↗</button>` : ""}
            ${liveUrl ? `<button type="button" class="card-mini-btn card-mini-btn-ok" data-open-url="${esc(liveUrl)}" title="Open live post (${esc(liveUrl)})">${isX ? "Live X ↗" : "Live Post ↗"}</button>` : ""}
          </div>
        </div>
      </article>`;
    }).join("");

    return `<section class="studio-section">
      <div class="studio-section-header">
        <div class="studio-section-title">
          <span class="kpi-dot" style="background:var(--ok)"></span>
          <span>Published · Substack &amp; X (${publishedItems.length})</span>
          <span class="studio-section-sub">Tracked vault drafts confirmed live on Substack or X Articles · keep checking off post-publish spin-offs here</span>
        </div>
      </div>
      <div class="published-shelf-grid">${cardsHtml}</div>
    </section>`;
  }

  function renderCompletedShelfHtml(completedItems) {
    const cardsHtml = completedItems.map((it) => {
      const pCol = pillarColor(it.pillar);
      const compDate = completedDateOf(it);
      const dest = (it.completedDestination || "").trim();
      const reopenStage = (itemLocation(it) === "non-substack" || String(it.vaultPath || "").startsWith("03_Outputs/Substack/Queue/")) ? "outline" : "drafting";
      return `<article class="completed-shelf-card" data-id="${esc(it.id)}">
        <div class="queue-row-head">
          <span class="pill pill-completed" title="Completed item (file kept in vault)">✓ Completed${compDate ? ` · ${esc(shortDate(compDate))}` : ""}</span>
          ${renderLocationPill(it)}
          ${dest ? `<span class="pill pill-destination" title="Outcome / Destination">${esc(dest)}</span>` : ""}
          <span class="pill pill-format-${esc(it.format || "article")}">${esc(it.format || "article")}</span>
          <span class="pill pill-neutral" style="border-color:${esc(pCol)}44;color:${esc(pCol)}">${esc(it.pillar)}</span>
        </div>
        <div class="queue-row-title">${esc(it.title)}</div>
        ${it.subtitle || it.notes ? `<div class="card-sub">${esc(it.subtitle || it.notes)}</div>` : ""}
        <div class="card-footer">
          <span>${it.vaultPath ? "📄 Vault" : "✓ Done"}${it.wordCount ? ` · ${it.wordCount}w` : ""}</span>
          <div style="display:flex;gap:4px;">
            ${it.vaultPath ? `<button type="button" class="card-mini-btn" data-open-vault="${esc(it.vaultPath)}" title="Open file in Write">Write ↗</button>` : ""}
            <button type="button" class="card-mini-btn" data-advance="${esc(it.id)}" data-next="${esc(reopenStage)}" title="Reopen back into active pipeline">Reopen</button>
          </div>
        </div>
      </article>`;
    }).join("");

    return `<section class="studio-section">
      <div class="studio-section-header">
        <div class="studio-section-title">
          <span class="kpi-dot" style="background:var(--done)"></span>
          <span>Completed · Off-Substack (${completedItems.length})</span>
          <span class="studio-section-sub">Finished Markdown files kept in place and excluded from the Substack publishing queue</span>
        </div>
      </div>
      ${cardsHtml
        ? `<div class="published-shelf-grid">${cardsHtml}</div>`
        : `<div class="empty-state">No completed off-Substack files match the current filters. Open any item and mark it Completed (Off-Substack) to keep it out of your Substack queue.</div>`}
    </section>`;
  }

  function bindStudioWorkspaceEvents(workspace) {
    workspace.querySelector("#btnWeekPrev")?.addEventListener("click", () => {
      weekOffset -= 1;
      renderPipeline();
    });
    workspace.querySelector("#btnWeekToday")?.addEventListener("click", () => {
      weekOffset = 0;
      renderPipeline();
    });
    workspace.querySelector("#btnWeekNext")?.addEventListener("click", () => {
      weekOffset += 1;
      renderPipeline();
    });

    workspace.querySelectorAll("[data-plan-week]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        openNewModal({ targetDate: btn.dataset.planWeek, stage: "drafting" });
      });
    });

    workspace.querySelectorAll("[data-set-date]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        updateItemTargetDate(btn.dataset.setDate, btn.dataset.dateVal);
      });
    });

    workspace.querySelectorAll("[data-date-input]").forEach((inp) => {
      inp.addEventListener("click", (e) => e.stopPropagation());
      inp.addEventListener("change", (e) => {
        e.stopPropagation();
        updateItemTargetDate(inp.dataset.dateInput, inp.value);
      });
    });

    workspace.querySelectorAll("[data-spinoff-id]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        toggleSpinoff(btn.dataset.spinoffId, btn.dataset.spinoffKey);
      });
    });

    workspace.querySelectorAll("[data-open-vault]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        openExternal(btn.dataset.openVault, { app: "write" });
      });
    });

    workspace.querySelectorAll("[data-open-url]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        openExternal(btn.dataset.openUrl);
      });
    });

    workspace.querySelectorAll("[data-handoff-id]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const it = (state.items || []).find((x) => x.id === btn.dataset.handoffId);
        if (it) handoffToSubstack(it);
      });
    });

    workspace.querySelectorAll("[data-handoff-x-id]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const it = (state.items || []).find((x) => x.id === btn.dataset.handoffXId);
        if (it) handoffToX(it);
      });
    });

    workspace.querySelectorAll("[data-publish-x]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        await publishXItem(btn.dataset.publishX);
      });
    });

    workspace.querySelectorAll("[data-advance]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        await moveStage(btn.dataset.advance, btn.dataset.next);
      });
    });

    workspace.querySelectorAll("[data-reconcile-card]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        const it = (state.items || []).find((x) => x.id === btn.dataset.reconcileCard);
        if (!it?.matchedPublished) return;
        await reconcileItems([{ id: it.id, url: it.matchedPublished.url, date: it.matchedPublished.date }]);
      });
    });

    workspace.querySelectorAll("[data-open-live]").forEach((el) => {
      el.addEventListener("click", (e) => {
        if (e.target.closest("button")) return;
        openExternal(el.dataset.openLive);
      });
    });

    workspace.querySelectorAll("[data-id]").forEach((el) => {
      el.addEventListener("click", (e) => {
        if (e.target.closest("button, input, select")) return;
        openDrawer(el.dataset.id);
      });
      el.addEventListener("dragstart", () => {
        draggedItemId = el.dataset.id;
        el.classList.add("dragging");
      });
      el.addEventListener("dragend", () => {
        draggedItemId = null;
        el.classList.remove("dragging");
        workspace.querySelectorAll(".drag-over").forEach((c) => c.classList.remove("drag-over"));
      });
    });

    workspace.querySelectorAll("[data-week-drop]").forEach((col) => {
      col.addEventListener("dragover", (e) => {
        e.preventDefault();
        col.classList.add("drag-over");
      });
      col.addEventListener("dragleave", () => col.classList.remove("drag-over"));
      col.addEventListener("drop", async (e) => {
        e.preventDefault();
        col.classList.remove("drag-over");
        if (draggedItemId) {
          await updateItemTargetDate(draggedItemId, col.dataset.weekDrop);
        }
      });
    });

    workspace.querySelectorAll("[data-bucket-stage]").forEach((bucket) => {
      bucket.addEventListener("dragover", (e) => {
        e.preventDefault();
        bucket.classList.add("drag-over");
      });
      bucket.addEventListener("dragleave", () => bucket.classList.remove("drag-over"));
      bucket.addEventListener("drop", async (e) => {
        e.preventDefault();
        bucket.classList.remove("drag-over");
        if (draggedItemId) {
          await moveStage(draggedItemId, bucket.dataset.bucketStage);
        }
      });
    });
  }

  function renderKanbanBoard(filtered, filteredPub) {
    // Also show latest 6 live Substack published items in the Published column alongside tracked ones
    const trackedPubUrls = new Set(
      filtered
        .filter((i) => i.stage === "published")
        .map((i) => canonUrlClient(liveUrlOf(i)))
        .filter(Boolean)
    );
    const livePubPreview = filteredPub.filter((p) => {
      const cu = canonUrlClient(p.url);
      return !cu || !trackedPubUrls.has(cu);
    }).slice(0, 6);

    const board = $("#kanbanBoard");
    board.innerHTML = state.stages.map((st) => {
      const meta = STAGE_META[st] || { label: st, dot: "#89b4fa" };
      const colItems = filtered.filter((it) => it.stage === st);
      const totalInCol = st === "published" ? colItems.length + livePubPreview.length : colItems.length;

      const cardsHtml = colItems.map((it) => {
        const pCol = pillarColor(it.pillar);
        const loc = itemLocation(it);
        const isNonSub = loc === "non-substack";
        const isX = loc === "x";
        const nextStageIdx = state.stages.indexOf(st) + 1;
        let nextStage = (st === "published" || st === "completed")
          ? null
          : (nextStageIdx < state.stages.length ? state.stages[nextStageIdx] : null);
        if (isNonSub && nextStage === "published") nextStage = "completed";
        const linkedUrl = liveUrlOf(it);
        const openUrl = linkedUrl || (isX ? xComposeUrl() : substackComposeUrl(it.format));
        const pubDate = publishedDateOf(it);
        const compDate = completedDateOf(it);
        const mp = (isNonSub || isX) ? null : it.matchedPublished;
        const openTitle = st === "published" && linkedUrl
          ? `Open live ${formatLabel(it.format)} (${linkedUrl})`
          : (isX
            ? "Copy X Article HTML & open X Articles composer"
            : `Copy formatted HTML ${it.format || "draft"} & open Substack`);
        return `<article class="card" draggable="true" data-id="${esc(it.id)}">
          <div class="card-top">
            <span class="pill pill-format-${esc(it.format || "article")}">${esc(formatLabel(it.format || "article"))}</span>
            ${renderLocationPill(it)}
            ${st === "published"
              ? `<span class="pill pill-published">✓ Published${pubDate ? ` · ${esc(shortDate(pubDate))}` : ""}</span>`
              : (st === "completed"
                ? `<span class="pill pill-completed">✓ Completed${compDate ? ` · ${esc(shortDate(compDate))}` : ""}</span>`
                : (mp
                  ? `<span class="pill pill-live-match" title="Detected live on Substack">Live · ${esc(shortDate(mp.date) || "Match")}</span>`
                  : (it.ndaa ? `<span class="pill pill-ndaa">${esc(it.ndaa)}</span>` : "")))}
          </div>
          <div class="card-title">${esc(it.title)}</div>
          ${it.subtitle || it.notes ? `<div class="card-sub">${esc(it.subtitle || it.notes)}</div>` : ""}
          <div class="card-tags">
            ${st === "completed" && it.completedDestination ? `<span class="pill pill-destination">${esc(it.completedDestination)}</span>` : ""}
            <span class="pill pill-neutral" style="border-color:${esc(pCol)}44;color:${esc(pCol)}">${esc(it.pillar)}</span>
            ${(isNonSub || isX) ? "" : `<span class="pill pill-neutral">${esc(it.section)}</span>`}
            ${geminiReasonPill("pipeline", it.id)}
          </div>
          <div class="card-footer">
            <span>${it.vaultPath ? (isNonSub ? "📘 Permanent" : "📄 Vault") : "💡 Card"}${it.wordCount ? ` · ${it.wordCount}w` : ""}${st === "published" ? (pubDate ? ` · ${shortDate(pubDate)}` : "") : (st === "completed" ? (compDate ? ` · ${shortDate(compDate)}` : "") : (it.targetDate ? ` · ${shortDate(it.targetDate)}` : ""))}</span>
            <div style="display:flex;gap:4px;">
              ${mp ? `<button class="card-mini-btn card-mini-btn-ok" data-reconcile-card="${esc(it.id)}" title="Mark Published on Substack">Publish ✓</button>` : ""}
              ${(st === "completed" || isNonSub)
                ? (it.vaultPath ? `<button class="card-mini-btn" data-open-vault="${esc(it.vaultPath)}" title="Open file in Write">Write ↗</button>` : "")
                : (st === "published" && linkedUrl
                  ? `<button class="card-mini-btn card-mini-btn-ok" data-open-url="${esc(openUrl)}" title="${esc(openTitle)}">${isX ? "Live X ↗" : "Live ↗"}</button>`
                  : (isX
                    ? `<button class="card-mini-btn ${linkedUrl ? "card-mini-btn-accent" : ""}" data-handoff-x-id="${esc(it.id)}" title="${esc(openTitle)}">X ↗</button>`
                    : `<button class="card-mini-btn ${linkedUrl ? "card-mini-btn-accent" : ""}" data-handoff-id="${esc(it.id)}" title="${esc(openTitle)}">Substack ↗</button>`))}
              ${nextStage ? `<button class="card-mini-btn" data-advance="${esc(it.id)}" data-next="${esc(nextStage)}" title="Move to ${esc(STAGE_META[nextStage].label)}">→</button>` : ""}
            </div>
          </div>
        </article>`;
      }).join("");

      const livePubHtml = st === "published" ? livePubPreview.map((p) => {
        const pCol = pillarColor(p.pillar);
        return `<article class="card" data-open-live="${esc(p.url)}" style="opacity:0.86;">
          <div class="card-top">
            <span class="pill pill-format-${esc(p.format)}">${esc(p.format)}</span>
            <span class="muted" style="font-size:10.5px;">${esc(shortDate(p.date))}</span>
          </div>
          <div class="card-title">${esc(p.title)}</div>
          <div class="card-tags">
            <span class="pill pill-neutral" style="border-color:${esc(pCol)}44;color:${esc(pCol)}">${esc(p.pillar)}</span>
            <span class="pill pill-neutral">${esc(p.section)}</span>
          </div>
          <div class="card-footer">
            <span>Live on Substack</span>
            ${p.url ? `<button class="card-mini-btn card-mini-btn-accent" data-open-url="${esc(p.url)}" title="Open on Substack (${esc(p.url)})">Substack ↗</button>` : ""}
          </div>
        </article>`;
      }).join("") : "";

      const bodyHtml = (cardsHtml + livePubHtml) || `<div class="empty-state">Drop a card here or add a new ${esc(meta.label.toLowerCase())} item</div>`;

      return `<div class="kanban-col" data-stage="${esc(st)}">
        <div class="kanban-col-header">
          <div class="col-title-wrap">
            <span class="kpi-dot" style="background:${meta.dot}"></span>
            <span>${esc(meta.label)}</span>
          </div>
          <span class="col-count">${totalInCol}</span>
        </div>
        <div class="kanban-cards">${bodyHtml}</div>
      </div>`;
    }).join("");

    // Bind card events & drag-drop
    board.querySelectorAll(".card[data-id]").forEach((el) => {
      el.addEventListener("click", (e) => {
        if (e.target.closest("button")) return;
        openDrawer(el.dataset.id);
      });
      el.addEventListener("dragstart", () => {
        draggedItemId = el.dataset.id;
        el.classList.add("dragging");
      });
      el.addEventListener("dragend", () => {
        draggedItemId = null;
        el.classList.remove("dragging");
        board.querySelectorAll(".kanban-col.drag-over").forEach((c) => c.classList.remove("drag-over"));
      });
    });

    board.querySelectorAll(".card[data-open-live]").forEach((el) => {
      el.addEventListener("click", (e) => {
        if (e.target.closest("button")) return;
        openExternal(el.dataset.openLive);
      });
    });

    board.querySelectorAll("[data-open-url]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        openExternal(btn.dataset.openUrl);
      });
    });

    board.querySelectorAll("[data-open-vault]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        openExternal(btn.dataset.openVault, { app: "write" });
      });
    });

    board.querySelectorAll("[data-handoff-id]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const it = (state.items || []).find((x) => x.id === btn.dataset.handoffId);
        if (it) handoffToSubstack(it);
      });
    });

    board.querySelectorAll("[data-handoff-x-id]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const it = (state.items || []).find((x) => x.id === btn.dataset.handoffXId);
        if (it) handoffToX(it);
      });
    });

    board.querySelectorAll("[data-advance]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        await moveStage(btn.dataset.advance, btn.dataset.next);
      });
    });

    board.querySelectorAll("[data-reconcile-card]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        const it = (state.items || []).find((x) => x.id === btn.dataset.reconcileCard);
        if (!it?.matchedPublished) return;
        await reconcileItems([{ id: it.id, url: it.matchedPublished.url, date: it.matchedPublished.date }]);
      });
    });

    board.querySelectorAll(".kanban-col").forEach((col) => {
      col.addEventListener("dragover", (e) => {
        e.preventDefault();
        col.classList.add("drag-over");
      });
      col.addEventListener("dragleave", () => col.classList.remove("drag-over"));
      col.addEventListener("drop", async (e) => {
        e.preventDefault();
        col.classList.remove("drag-over");
        if (draggedItemId) {
          await moveStage(draggedItemId, col.dataset.stage);
        }
      });
    });
  }

  async function moveStage(id, newStage) {
    try {
      await apiPost("/api/items/update", { id, stage: newStage });
      showToast(`Moved to ${STAGE_META[newStage]?.label || newStage}`);
      await refreshState(false);
    } catch {
      showToast("Failed to update stage");
    }
  }

  // ---- VIEW 2: Open Brain Ideas ----
  function renderBrain() {
    const brain = state.brain || {};
    const underP = (brain.underservedPillars || []).map((p) =>
      `<span class="pill pill-neutral" style="border-color:${esc(pillarColor(p))}55;color:${esc(pillarColor(p))}">${esc(p)}</span>`
    ).join(" ");
    const underF = (brain.underservedFormats || []).map((f) =>
      `<span class="pill pill-format-${esc(f)}">${esc(f)}</span>`
    ).join(" ");

    const vaultLabel = (() => {
      const vp = String(state.vaultPath || "").replace(/[\\/]+$/, "");
      return vp ? vp.split(/[\\/]/).pop() : "Markdown Vault";
    })();

    $("#brainBanner").innerHTML = `
      <div>
        <div style="font-weight:700;font-size:13.5px;margin-bottom:3px;">Open Brain Idea Engine · <code>${esc(vaultLabel)}</code></div>
        <div class="muted" style="font-size:12px;">Scanned <strong>${brain.scanned || 0}</strong> active notes across Quick Captures, Concepts &amp; Themes, Podcast Prep, and Projects (Permanent Notes excluded unless opted in).</div>
      </div>
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
        <span class="muted" style="font-size:11px;font-weight:700;">NEEDS LOVE NEXT:</span>
        ${underP || '<span class="muted">Balanced</span>'}
        ${underF}
      </div>
    `;

    const q = ($("#brainSearch").value || "").trim().toLowerCase();
    const fSource = $("#brainSource").value;
    const fLocation = $("#brainLocation")?.value || "";
    const fPillar = $("#brainPillar").value;
    const fFormat = $("#brainFormat").value;

    const list = rankByGemini("brain", (brain.suggestions || []).filter((s) => {
      if (fSource && s.sourceBucket !== fSource) return false;
      if (fLocation) {
        const dests = Array.isArray(s.destinations) ? s.destinations : [s.suggestedLocation || "substack"];
        if (s.suggestedLocation !== fLocation && !dests.includes(fLocation)) return false;
      }
      if (fPillar && s.suggestedPillar !== fPillar) return false;
      if (fFormat && s.suggestedFormat !== fFormat) return false;
      if (q) {
        const hay = `${s.title} ${s.excerpt} ${s.sourceBucket} ${s.suggestedLocation || ""} ${(s.tags || []).join(" ")}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      if (!matchesAdvancedFilters("brain", s)) return false;
      return true;
    }));

    renderGeminiUiForScope("brain");

    const grid = $("#ideasGrid");
    if (list.length === 0) {
      grid.innerHTML = `<div class="empty-state" style="grid-column:1/-1;">No matching Open Brain ideas found. Try clearing filters or restoring dismissed seeds.</div>`;
      return;
    }

    grid.innerHTML = list.map((s) => {
      const pCol = pillarColor(s.suggestedPillar);
      const sugLoc = s.suggestedLocation === "x" ? "x" : "substack";
      const dests = Array.isArray(s.destinations) && s.destinations.length ? s.destinations : [sugLoc];
      const targetBadges = dests.map((d) =>
        d === "x"
          ? `<span class="pill pill-loc-x" title="Eligible for X Articles">𝕏 Articles</span>`
          : `<span class="pill pill-loc-substack" title="Eligible for Substack">Substack</span>`
      ).join("");
      const primaryLoc = sugLoc;
      const altLoc = primaryLoc === "x" ? "substack" : "x";
      return `<article class="idea-card">
        <div class="card-top">
          <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
            <span class="pill pill-format-${esc(s.suggestedFormat)}">${esc(formatLabel(s.suggestedFormat))}</span>
            ${targetBadges}
            <span class="pill pill-neutral">${esc(s.sourceBucket)}</span>
            ${s.suggestedNdaa ? `<span class="pill pill-ndaa">${esc(s.suggestedNdaa)}</span>` : ""}
          </div>
          <span class="muted" style="font-size:11px;">${s.wordCount ? `${s.wordCount}w` : ""}</span>
        </div>
        <div class="card-title" style="font-size:13.5px;">${esc(s.title)}</div>
        <div class="idea-excerpt">${esc(s.excerpt || "Click Preview or Open File to inspect this Open Brain note.")}</div>
        <div class="card-tags">
          <span class="pill pill-neutral" style="border-color:${esc(pCol)}44;color:${esc(pCol)}">${esc(s.suggestedPillar)}</span>
          ${primaryLoc === "x" ? "" : `<span class="pill pill-neutral">${esc(s.suggestedSection)}</span>`}
          ${geminiReasonPill("brain", s.id)}
          ${(s.reasons || []).map((r) => `<span class="pill pill-reason">${esc(r)}</span>`).join("")}
        </div>
        <div class="idea-actions">
          <button class="btn btn-primary btn-sm" data-promote-draft="${esc(s.id)}" data-promote-loc="${esc(primaryLoc)}">${primaryLoc === "x" ? "Create X Draft .md" : "Create Draft .md"}</button>
          <button class="btn btn-sm" data-promote-draft="${esc(s.id)}" data-promote-loc="${esc(altLoc)}" title="Compile into ${altLoc === "x" ? "03_Outputs/X/Queue/" : "03_Outputs/Substack/Queue/"}">${altLoc === "x" ? "+ X Draft" : "+ Substack Draft"}</button>
          <button class="btn btn-sm" data-promote-idea="${esc(s.id)}" data-promote-loc="${esc(primaryLoc)}">+ Idea</button>
          ${s.path ? `<button class="btn btn-ghost btn-sm" data-preview="${esc(s.path)}" data-title="${esc(s.title)}">Preview</button>` : ""}
          ${s.path ? `<button class="btn btn-ghost btn-sm" data-open-file="${esc(s.path)}">Open ↗</button>` : ""}
          <button class="btn btn-ghost btn-sm" style="margin-left:auto;" data-dismiss="${esc(s.id)}" title="Hide suggestion">✕</button>
        </div>
      </article>`;
    }).join("");

    const byId = Object.fromEntries(list.map((s) => [s.id, s]));

    grid.querySelectorAll("[data-promote-idea]").forEach((btn) => {
      btn.addEventListener("click", () => promoteSuggestion(byId[btn.dataset.promoteIdea], false, btn.dataset.promoteLoc));
    });
    grid.querySelectorAll("[data-promote-draft]").forEach((btn) => {
      btn.addEventListener("click", () => promoteSuggestion(byId[btn.dataset.promoteDraft], true, btn.dataset.promoteLoc));
    });
    grid.querySelectorAll("[data-open-file]").forEach((btn) => {
      btn.addEventListener("click", () => openExternal(btn.dataset.openFile));
    });
    grid.querySelectorAll("[data-preview]").forEach((btn) => {
      btn.addEventListener("click", () => openNotePreview(btn.dataset.preview, btn.dataset.title));
    });
    grid.querySelectorAll("[data-dismiss]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await apiPost("/api/brain/dismiss", { id: btn.dataset.dismiss });
        showToast("Suggestion dismissed");
        await refreshState(false);
      });
    });
  }

  async function promoteSuggestion(s, createDraft, targetLoc) {
    if (!s) return;
    const loc = targetLoc || s.suggestedLocation || "substack";
    const isX = loc === "x";
    try {
      const res = await apiPost("/api/items", {
        title: s.title,
        subtitle: "",
        stage: createDraft ? "outline" : "idea",
        location: loc,
        workflow: isX && s.substackStatus === "published" ? "cross-post" : "write-first",
        format: isX ? "x-article" : (s.suggestedFormat === "x-article" ? "article" : (s.suggestedFormat || "article")),
        pillar: s.suggestedPillar || state.pillars?.[0]?.name || "Core Essays",
        section: isX ? "X Articles" : (s.suggestedSection || state.sections?.[0]?.name || "Main"),
        ndaa: s.suggestedNdaa || "",
        sourcePath: s.relPath || s.path || "",
        notes: s.excerpt || "",
        createVaultDraft: createDraft,
      });
      showToast(createDraft
        ? (isX ? "Compiled X Article draft in 03_Outputs/X/Queue/" : "Compiled vault draft in 03_Outputs/Substack/")
        : "Added to Pipeline Ideas");
      await refreshState(false);
      if (res.item?.id) openDrawer(res.item.id);
    } catch {
      showToast("Failed to promote idea");
    }
  }

  // ---- VIEW 3: Published & Analytics ----
  function renderBarChart(title, entries, colorFn) {
    const maxVal = Math.max(1, ...entries.map(([, v]) => v));
    const total = entries.reduce((acc, [, v]) => acc + v, 0);
    const rows = entries.map(([label, val]) => {
      const pct = Math.round((val / maxVal) * 100);
      const share = total ? Math.round((val / total) * 100) : 0;
      return `<div class="bar-row">
        <div class="bar-row-top">
          <span>${esc(label)}</span>
          <span class="muted">${val} (${share}%)</span>
        </div>
        <div class="bar-track">
          <div class="bar-fill" style="width:${pct}%;background:${esc(colorFn(label))};"></div>
        </div>
      </div>`;
    }).join("");
    return `<div class="chart-card">
      <div class="chart-title">${esc(title)}</div>
      ${rows || '<div class="muted" style="font-size:12px;">No data yet</div>'}
    </div>`;
  }

  function renderPublished() {
    const an = state.analytics || {};
    const pillarEntries = (state.pillars || []).map((p) => [p.name, an.pillars?.[p.name] || 0]);
    const sectionEntries = (state.sections || []).map((s) => [s.name, an.sections?.[s.name] || 0]);
    const fmtColors = { article: "#89b4fa", "x-article": "#f1f5f9", note: "#cba6f7", podcast: "#f9e2af", video: "#f38ba8", live: "#94e2d5" };
    const formatEntries = state.formats.map((f) => [formatLabel(f), an.formats?.[f] || 0]);
    const channelEntries = [
      ["Substack", an.channels?.substack || 0],
      ["X Articles", an.channels?.x || 0],
    ];
    const ndaaEntries = state.ndaaStages.map((n) => [n, an.ndaa?.[n] || 0]);

    $("#analyticsGrid").innerHTML =
      renderBarChart("Business Pillar Balance", pillarEntries, pillarColor) +
      renderBarChart("Channels", channelEntries, (c) => (c === "X Articles" ? "#f1f5f9" : "#fab387")) +
      renderBarChart("Substack Sections", sectionEntries, sectionColor) +
      renderBarChart("Content Formats", formatEntries, (lbl) => fmtColors[lbl.toLowerCase().replace(" ", "-")] || "#89b4fa") +
      renderBarChart(lensLabel(), ndaaEntries, () => "#a6e3a1");

    const q = ($("#pubSearch").value || "").trim().toLowerCase();
    const fChannel = $("#pubChannel")?.value || "";
    const fPillar = $("#pubPillar").value;
    const fSection = $("#pubSection").value;
    const fFormat = $("#pubFormat").value;

    const list = rankByGemini("published", (state.published || []).filter((p) => {
      if (fChannel && (p.channel || "substack") !== fChannel) return false;
      if (fPillar && p.pillar !== fPillar) return false;
      if (fSection && p.section !== fSection) return false;
      if (fFormat && p.format !== fFormat) return false;
      if (q && !`${p.title} ${p.subtitle} ${p.pillar} ${p.section} ${p.channel || ""}`.toLowerCase().includes(q)) return false;
      if (!matchesAdvancedFilters("published", p)) return false;
      return true;
    }));

    renderGeminiUiForScope("published");

    const pOpts = (state.pillars || []).map((p) => p.name);
    const sOpts = (state.sections || []).map((s) => s.name);

    const el = $("#publishedList");
    if (list.length === 0) {
      el.innerHTML = `<div class="empty-state">No published items match these filters.</div>`;
      return;
    }

    const byPubId = Object.fromEntries(list.map((p) => [p.id, p]));

    el.innerHTML = list.map((p) => {
      const isX = (p.channel || "substack") === "x";
      const pubKey = p.pubKey || p.url || p.vaultPath || "";
      const liDate = p.shares?.linkedin || "";
      const xDate = p.shares?.x || "";
      const liPending = !liDate && pendingShares.has(`${pubKey}|linkedin`);
      const xPending = !xDate && pendingShares.has(`${pubKey}|x`);

      const makeSelect = (cls, opts, val, blankLabel, disabled = false) => {
        let html = `<select class="pub-inline-select ${cls}" data-key="${esc(pubKey)}" ${disabled ? "disabled" : ""}>`;
        if (blankLabel !== undefined) html += `<option value="">${blankLabel}</option>`;
        for (const o of opts) {
          html += `<option value="${esc(o)}" ${o === val ? "selected" : ""}>${esc(o)}</option>`;
        }
        return html + "</select>";
      };

      const titleTarget = p.url
        ? `data-open="${esc(p.url)}"`
        : (p.vaultPath ? `data-open-vault="${esc(p.vaultPath)}"` : "");

      return `<div class="pub-row">
        <div style="display:flex;gap:4px;align-items:center;flex-wrap:wrap;">
          <span class="pill pill-format-${esc(p.format)}">${esc(isX ? "𝕏 Article" : formatLabel(p.format))}</span>
        </div>
        <div style="min-width:0;">
          <span class="pub-title-link" ${titleTarget} title="${esc(p.title)}">${esc(p.title)}</span>
          <span class="pub-date">${esc(shortDate(p.date))}${isX ? " · 03_Outputs/X/Published" : (p.taggedManually ? " · tagged" : " · auto")}</span>
          ${geminiReasonPill("published", p.id)}
        </div>
        ${makeSelect("sel-pillar", pOpts, p.pillar)}
        ${isX
          ? `<span class="pill pill-loc-x" style="justify-self:start;">X Articles</span>`
          : makeSelect("sel-section", sOpts, p.section)}
        ${makeSelect("sel-ndaa", state.ndaaStages, p.ndaa, `${esc(lensLabel())}…`)}
        <div class="share-group">
          ${p.vaultPath ? `<button class="share-chip" data-open-vault="${esc(p.vaultPath)}" title="Open local Markdown archive in Write">Write ↗</button>` : ""}
          ${p.url ? `<button class="share-chip open-url-chip" data-open="${esc(p.url)}" title="Open published ${esc(formatLabel(p.format))} in browser">${isX ? "X ↗" : "Substack ↗"}</button>` : ""}
          ${!isX && p.format !== "note" ? `<button class="share-chip" data-adapt-pub-id="${esc(p.id)}" title="Create an X Article cross-post draft in 03_Outputs/X/Queue/">Adapt → X</button>` : ""}
          ${p.url ? `
            <button class="share-chip ${liDate ? "shared" : ""}" data-share-key="${esc(pubKey)}" data-share-url="${esc(p.url)}" data-platform="linkedin" data-shared="${liDate ? "1" : ""}" data-title="${esc(p.title)}" title="${liDate ? "Click to undo LinkedIn share" : "Share on LinkedIn"}">
              ${liDate ? `LI ✓ ${shortDate(liDate)}` : "LinkedIn"}
            </button>
            ${liPending ? `<button class="share-chip shared" data-mark-key="${esc(pubKey)}" data-platform="linkedin">✓ Mark</button>` : ""}
            <button class="share-chip ${xDate ? "shared" : ""}" data-share-key="${esc(pubKey)}" data-share-url="${esc(p.url)}" data-platform="x" data-shared="${xDate ? "1" : ""}" data-title="${esc(p.title)}" title="${xDate ? "Click to undo X share" : "Share on X"}">
              ${xDate ? `X ✓ ${shortDate(xDate)}` : "X"}
            </button>
            ${xPending ? `<button class="share-chip shared" data-mark-key="${esc(pubKey)}" data-platform="x">✓ Mark</button>` : ""}
          ` : ""}
        </div>
      </div>`;
    }).join("");

    el.querySelectorAll("[data-open]").forEach((a) => {
      a.addEventListener("click", () => openExternal(a.dataset.open));
    });
    el.querySelectorAll("[data-open-vault]").forEach((a) => {
      a.addEventListener("click", () => openExternal(a.dataset.openVault, { app: "write" }));
    });
    el.querySelectorAll("[data-adapt-pub-id]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const p = byPubId[btn.dataset.adaptPubId];
        if (!p) return;
        adaptToXArticle({
          title: p.title,
          subtitle: p.subtitle || "",
          pillar: p.pillar || "",
          ndaa: p.ndaa || "",
          url: p.url || "",
        });
      });
    });
    el.querySelectorAll(".sel-pillar").forEach((sel) => {
      sel.addEventListener("change", () => tagPublished(sel.dataset.key, { pillar: sel.value }));
    });
    el.querySelectorAll(".sel-section").forEach((sel) => {
      sel.addEventListener("change", () => tagPublished(sel.dataset.key, { section: sel.value }));
    });
    el.querySelectorAll(".sel-ndaa").forEach((sel) => {
      sel.addEventListener("change", () => tagPublished(sel.dataset.key, { ndaa: sel.value }));
    });
    el.querySelectorAll("[data-share-key]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const key = btn.dataset.shareKey;
        const url = btn.dataset.shareUrl;
        const platform = btn.dataset.platform;
        if (btn.dataset.shared === "1") {
          await apiPost("/api/published/share", { key, url, platform, undo: true });
          showToast(`Unmarked ${platform} share`);
          await refreshState(false);
        } else {
          openExternal(shareUrl(platform, { url, title: btn.dataset.title }));
          pendingShares.add(`${key}|${platform}`);
          renderPublished();
        }
      });
    });
    el.querySelectorAll("[data-mark-key]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const key = btn.dataset.markKey;
        const platform = btn.dataset.platform;
        pendingShares.delete(`${key}|${platform}`);
        await apiPost("/api/published/share", { key, url: key, platform, undo: false });
        showToast(`Marked shared on ${platform}`);
        await refreshState(false);
      });
    });
  }

  async function tagPublished(key, patch) {
    try {
      await apiPost("/api/published/tag", { key, url: key, ...patch });
      showToast("Updated post classification");
      await refreshState(false);
    } catch {
      showToast("Could not save tag");
    }
  }

  // ---- VIEW 4: Pillars & Sections ----
  function renderTaxonomy() {
    const pillars = state.pillars || [];
    const sections = state.sections || [];

    $("#pillarsEditor").innerHTML = pillars.map((p, idx) => `
      <div class="tax-item" data-p-idx="${idx}">
        <div class="tax-row">
          <input type="color" class="p-color" value="${esc(safeColor(p.color, "#89b4fa"))}" />
          <input type="text" class="p-name" value="${esc(p.name)}" placeholder="Pillar name" style="flex:1;font-weight:600;" />
          <input type="number" class="p-target" value="${Number(p.weeklyTarget || 1)}" min="0" max="14" style="width:62px;" title="Weekly target" />
          <button class="btn btn-ghost btn-sm p-del" title="Remove">✕</button>
        </div>
        <div class="tax-row">
          <input type="text" class="p-desc" value="${esc(p.description || "")}" placeholder="Short description" style="flex:1;" />
        </div>
      </div>
    `).join("") + `<div style="display:flex;justify-content:flex-end;"><button class="btn btn-primary btn-sm" id="btnSavePillars">Save Pillars</button></div>`;

    $("#sectionsEditor").innerHTML = sections.map((s, idx) => `
      <div class="tax-item" data-s-idx="${idx}">
        <div class="tax-row">
          <input type="color" class="s-color" value="${esc(safeColor(s.color, "#94e2d5"))}" />
          <input type="text" class="s-name" value="${esc(s.name)}" placeholder="Substack section name" style="flex:1;font-weight:600;" />
          <input type="text" class="s-subid" value="${esc(s.substackSectionId ?? "")}" placeholder="Section ID" style="width:92px;" title="Optional Substack section_id" />
          <button class="btn btn-ghost btn-sm s-del" title="Remove">✕</button>
        </div>
        <div class="tax-row">
          <input type="text" class="s-desc" value="${esc(s.description || "")}" placeholder="Section focus" style="flex:1;" />
        </div>
      </div>
    `).join("") + `<div style="display:flex;justify-content:flex-end;"><button class="btn btn-primary btn-sm" id="btnSaveSections">Save Sections</button></div>`;

    $("#pillarsEditor").querySelectorAll(".p-del").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const idx = Number(btn.closest(".tax-item").dataset.pIdx);
        const next = pillars.filter((_, i) => i !== idx);
        await apiPost("/api/taxonomy", { pillars: next });
        showToast("Removed pillar");
        await refreshState(false);
      });
    });

    $("#sectionsEditor").querySelectorAll(".s-del").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const idx = Number(btn.closest(".tax-item").dataset.sIdx);
        const next = sections.filter((_, i) => i !== idx);
        await apiPost("/api/taxonomy", { sections: next });
        showToast("Removed section");
        await refreshState(false);
      });
    });

    $("#btnSavePillars").addEventListener("click", async () => {
      const next = Array.from($("#pillarsEditor").querySelectorAll(".tax-item")).map((row, idx) => {
        const name = row.querySelector(".p-name").value.trim() || `Pillar ${idx + 1}`;
        return {
          id: name.toLowerCase().replace(/[^a-z0-9]+/g, "-"),
          name,
          color: row.querySelector(".p-color").value,
          weeklyTarget: Number(row.querySelector(".p-target").value) || 1,
          description: row.querySelector(".p-desc").value.trim(),
        };
      });
      await apiPost("/api/taxonomy", { pillars: next });
      showToast("Saved business pillars");
      await refreshState(false);
    });

    $("#btnSaveSections").addEventListener("click", async () => {
      const next = Array.from($("#sectionsEditor").querySelectorAll(".tax-item")).map((row, idx) => {
        const name = row.querySelector(".s-name").value.trim() || `Section ${idx + 1}`;
        const rawId = row.querySelector(".s-subid").value.trim();
        return {
          id: name.toLowerCase().replace(/[^a-z0-9]+/g, "-"),
          name,
          substackSectionId: /^\d+$/.test(rawId) ? Number(rawId) : null,
          color: row.querySelector(".s-color").value,
          description: row.querySelector(".s-desc").value.trim(),
        };
      });
      await apiPost("/api/taxonomy", { sections: next });
      showToast("Saved Substack sections");
      await refreshState(false);
    });

    const gem = state.gemini || {};
    const gPill = $("#geminiStatusPill");
    if (gPill) {
      if (gem.activeBackend === "api") {
        gPill.textContent = `Gemini API Connected (${gem.model}) ✓`;
        gPill.className = "pill pill-published";
      } else if (gem.activeBackend === "agy") {
        gPill.textContent = `Antigravity CLI (agy) Ready ✓`;
        gPill.className = "pill pill-published";
      } else if (gem.activeBackend === "cli") {
        gPill.textContent = `Gemini CLI Ready (${gem.model}) ✓`;
        gPill.className = "pill pill-published";
      } else {
        gPill.textContent = "Not Configured";
        gPill.className = "pill pill-neutral";
      }
    }

    const gBox = $("#geminiSettingsBox");
    if (gBox) {
      const models = gem.supportedModels || [{ id: "gemini-2.5-pro", label: "Gemini 2.5 Pro" }];
      const modeOpts = [
        ["auto", "Auto (API Key → Antigravity CLI → Gemini CLI)"],
        ["agy", "Antigravity CLI (agy · Google / Gemini Pro account)"],
        ["api", "Gemini API Key Only (Google AI Studio · Direct HTTPS)"],
        ["cli", "Gemini CLI Only (gemini)"],
      ].map(([v, lbl]) => `<option value="${v}" ${(gem.mode || "auto") === v ? "selected" : ""}>${lbl}</option>`).join("");
      const modelOpts = models.map((m) => `<option value="${esc(m.id)}" ${(gem.model || "gemini-2.5-pro") === m.id ? "selected" : ""}>${esc(m.label || m.id)}</option>`).join("");

      gBox.innerHTML = `
        <div class="gemini-settings-grid">
          <label class="field">
            <span>Auth Backend</span>
            <select id="gemCfgMode">${modeOpts}</select>
          </label>
          <label class="field">
            <span>Gemini Model</span>
            <select id="gemCfgModel">${modelOpts}</select>
          </label>
          <label class="field">
            <span>Local Gemini API Key (optional · stored 0600 locally, never synced)</span>
            <input type="password" id="gemCfgKey" placeholder="${gem.apiKeyStatus === "ok" ? "Key saved locally (paste new key to replace)" : "Paste Google AI Studio key (AIza…)"}" autocomplete="off" />
          </label>
        </div>
        <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:4px;">
          <button type="button" class="btn btn-gemini btn-sm" id="btnGemSaveCfg">Save Gemini Settings</button>
          <button type="button" class="btn btn-sm" id="btnGemTestCfg">Test Connection</button>
          ${gem.apiKeyStatus === "ok" && gem.apiKeySource === "local-file" ? `<button type="button" class="btn btn-ghost btn-sm" id="btnGemClearKey">Clear Saved Key</button>` : ""}
          <span class="muted" id="gemTestOut" style="font-size:11.5px;"></span>
        </div>
        <div class="muted" style="font-size:11.5px;display:flex;flex-direction:column;gap:4px;margin-top:4px;">
          <div><strong>Antigravity CLI (<code>agy</code>):</strong> ${gem.agyAvailable ? `<code>${esc(gem.agyPath)}</code> ✓ (uses your signed-in Google / Gemini Pro Antigravity account — no API key needed)` : `Not found on PATH`}</div>
          <div><strong>API Key Status:</strong> <code>${esc(gem.apiKeyStatus || "unconfigured")}</code>${gem.apiKeySource ? ` (${esc(gem.apiKeySource)})` : ""} · <strong>Local File:</strong> <code>${esc(gem.keyFilePath || "~/.config/bnleez-press/gemini-key")}</code></div>
          <div><strong>Privacy:</strong> Only non-restricted note metadata (titles, pillars, tags, word counts, and short excerpts) is sent. Restricted folders and private notes are never included.</div>
        </div>
      `;

      $("#btnGemSaveCfg")?.addEventListener("click", async () => {
        try {
          const payload = {
            mode: $("#gemCfgMode").value,
            model: $("#gemCfgModel").value,
          };
          const rawKey = ($("#gemCfgKey").value || "").trim();
          if (rawKey) payload.apiKey = rawKey;
          await apiPost("/api/gemini/config", payload);
          showToast("Saved Gemini Pro settings");
          await refreshState(false);
        } catch (err) {
          showToast(err?.message || "Could not save Gemini settings");
        }
      });

      $("#btnGemClearKey")?.addEventListener("click", async () => {
        try {
          await apiPost("/api/gemini/config", { clearKey: true });
          showToast("Cleared saved Gemini API key");
          await refreshState(false);
        } catch {
          showToast("Could not clear API key");
        }
      });

      $("#btnGemTestCfg")?.addEventListener("click", async () => {
        const out = $("#gemTestOut");
        if (out) out.textContent = "Testing connection…";
        try {
          const res = await apiPost("/api/gemini/test", {
            mode: $("#gemCfgMode").value,
            model: $("#gemCfgModel").value,
          });
          if (out) out.textContent = `✓ ${res.message} (${res.latencyMs}ms)`;
          showToast(res.message);
        } catch (err) {
          if (out) out.textContent = `✕ ${err?.message || "Connection test failed"}`;
          showToast(err?.message || "Connection test failed");
        }
      });
    }

    const cs = state.substack?.cookieStatus || "unconfigured";
    const pill = $("#cookieStatusPill");
    pill.textContent = cs === "ok" ? "Live Drafts Connected ✓" : `Live Drafts Cookie: ${cs}`;
    pill.className = `pill ${cs === "ok" ? "pill-ndaa" : "pill-neutral"}`;

    const pubHost = (() => {
      try {
        return new URL(state.publicationUrl || "https://example.substack.com").hostname.replace(/^www\./, "");
      } catch {
        return state.publicationUrl || "your-publication.substack.com";
      }
    })();

    $("#syncInfoBox").innerHTML = `
      <div><strong>Substack Publication:</strong> <code>${esc(state.publicationUrl)}</code> · <strong>Published synced:</strong> ${state.substack?.totalPublished || 0} items (read-only unofficial public JSON + Notes)</div>
      <div><strong>X Articles Workspace:</strong> <code>${esc(state.vaultPath)}/03_Outputs/X/</code> · <strong>Active drafts:</strong> ${state.x?.activeDrafts || 0} · <strong>Published archived:</strong> ${state.x?.totalPublished || 0} (local-first; zero X scraping or cookies)</div>
      <div><strong>Vault Tracker File:</strong> <code>${esc(state.vaultPath)}/99_System/Publishing/publication-manager.json</code> (atomic writes, sync-safe)</div>
      <div><strong>Syndication File:</strong> <code>${esc(state.vaultPath)}/99_System/Publishing/syndication.json</code></div>
      <div><strong>Optional Live Substack Drafts (Advanced — Security &amp; ToS Notice):</strong> <code>connect.sid</code> is a <strong>full-access session cookie</strong> for your Substack account (treat it like a password; never sync, share, or commit it). Automated use of session cookies or undocumented endpoints may conflict with Substack’s Terms of Use. If you still choose to mirror your own live drafts locally, copy <code>connect.sid</code> from DevTools → Application → Cookies on <code>${esc(pubHost)}</code> and run:<br/>
      <code>(umask 077; mkdir -p ~/.config/bnleez-press &amp;&amp; read -rs c &amp;&amp; printf '%s\\n' "$c" &gt; ~/.config/bnleez-press/substack-cookie)</code></div>
      <div class="muted" style="font-size:11.5px;margin-top:4px;"><strong>Brand &amp; Affiliation Notice:</strong> <strong>bnleez Press™</strong> is an independent, unofficial open-source project by Benjamin L. Stewart and is not affiliated with, endorsed by, or sponsored by Substack Inc. or X Corp. “Substack” is a trademark of Substack Inc.; “X” is a trademark of X Corp.</div>
    `;
  }

  // ---- Slide-Over Drawer ----
  function openDrawer(itemId) {
    const it = (state.items || []).find((x) => x.id === itemId);
    if (!it) return;
    activeDrawerId = itemId;
    const initLoc = itemLocation(it);
    const initIsX = initLoc === "x";

    $("#drawerEyebrow").textContent = `${formatLabel(it.format || "article").toUpperCase()} · ${(STAGE_META[it.stage]?.label || it.stage).toUpperCase()} · ${locationLabel(initLoc).toUpperCase()}`;
    $("#drawerHeading").textContent = it.title;

    const pOpts = (state.pillars || []).map((p) => `<option value="${esc(p.name)}" ${p.name === it.pillar ? "selected" : ""}>${esc(p.name)}</option>`).join("");
    const sOpts = (state.sections || []).map((s) => `<option value="${esc(s.name)}" ${s.name === it.section ? "selected" : ""}>${esc(s.name)}</option>`).join("");
    const stOpts = state.stages.map((st) => {
      const lbl = STAGE_META[st]?.label || st;
      const disabledAttr = (initLoc === "non-substack" && st === "published") ? "disabled" : "";
      return `<option value="${esc(st)}" ${st === it.stage ? "selected" : ""} ${disabledAttr}>${esc(lbl)}</option>`;
    }).join("");
    const locLockedPublished = (
      it.stage === "published"
      || String(it.vaultPath || "").startsWith("03_Outputs/Substack/Published/")
      || String(it.vaultPath || "").startsWith("03_Outputs/X/Published/")
    );
    const locOpts = [
      { value: "substack", label: "Substack" },
      { value: "x", label: "X Articles" },
      { value: "non-substack", label: "Permanent Notes" },
    ].map((opt) => {
      const dis = (locLockedPublished && opt.value !== initLoc) ? "disabled" : "";
      return `<option value="${esc(opt.value)}" ${opt.value === initLoc ? "selected" : ""} ${dis}>${esc(opt.label)}</option>`;
    }).join("");
    const fOpts = state.formats.map((f) => `<option value="${esc(f)}" ${f === it.format ? "selected" : ""}>${esc(formatLabel(f))}</option>`).join("");
    const wfVal = it.workflow || "write-first";
    const wfOpts = [
      { value: "write-first", label: "Write-First (Original)" },
      { value: "cross-post", label: "Cross-Post (From Substack)" },
      { value: "substack-first", label: "Substack-First" },
    ].map((w) => `<option value="${esc(w.value)}" ${w.value === wfVal ? "selected" : ""}>${esc(w.label)}</option>`).join("");
    const nOpts = `<option value="">None</option>` + state.ndaaStages.map((n) => `<option value="${esc(n)}" ${n === it.ndaa ? "selected" : ""}>${esc(n)}</option>`).join("");
    const destPresets = state.completedDestinations || ["Permanent Note", "Shared Directly", "Classroom", "Website", "Internal Reference", "Book / Manuscript", "Private Archive"];

    const checks = CHECKLISTS[it.format || (initIsX ? "x-article" : "article")] || CHECKLISTS.article;
    const savedChecks = it.checklist || {};
    const checklistHtml = checks.map((label, idx) => {
      const done = !!savedChecks[String(idx)];
      return `<label class="checklist-item ${done ? "done" : ""}">
        <input type="checkbox" class="dr-chk" data-cidx="${idx}" ${done ? "checked" : ""} />
        <span>${esc(label)}</span>
      </label>`;
    }).join("");

    const savedSpinoffs = it.spinoffs || {};
    const spinoffChecksHtml = SPINOFFS.map((s) => {
      const done = !!savedSpinoffs[s.key];
      return `<label class="checklist-item ${done ? "done" : ""}">
        <input type="checkbox" class="dr-spinoff" data-skey="${esc(s.key)}" ${done ? "checked" : ""} />
        <span>${esc(s.label)}</span>
      </label>`;
    }).join("");

    const pubDate = publishedDateOf(it);
    const compDate = completedDateOf(it);
    const compDest = (it.completedDestination || "").trim();
    const liveUrl = liveUrlOf(it);
    const initUrlVal = initIsX ? (it.xUrl || "") : (it.substackUrl || "");
    const drawerStatusBanner = it.stage === "published"
      ? `<div class="drawer-status-banner">
          <div>
            <strong>✓ Published on ${initIsX ? "X Articles" : "Substack"}</strong>${pubDate ? ` · ${esc(shortDate(pubDate))}` : ""}
            ${it.autoPublished ? `<div class="muted" style="font-size:11px;">Auto-synced via ${esc(it.autoPublishedReason || "live match")}</div>` : ""}
          </div>
          ${liveUrl ? `<button type="button" class="btn btn-sm card-mini-btn-ok" id="btnDrBannerLive">${initIsX ? "Open Live X Article ↗" : "Open Live Post ↗"}</button>` : ""}
        </div>`
      : (it.stage === "completed"
        ? `<div class="drawer-status-banner drawer-status-banner-done">
            <div>
              <strong>✓ Completed (Off-Platform)</strong>${compDate ? ` · ${esc(shortDate(compDate))}` : ""}
              <div class="muted" style="font-size:11px;">${compDest ? `Outcome / Destination: ${esc(compDest)}` : "File kept in vault · excluded from publishing queue"}</div>
            </div>
            <button type="button" class="btn btn-ghost btn-sm" id="btnDrReopen">Reopen to Queue</button>
          </div>`
        : (!initIsX && it.matchedPublished
          ? `<div class="drawer-status-banner">
              <div>
                <strong>✦ Live Post Detected on Substack</strong>${it.matchedPublished.date ? ` · ${esc(shortDate(it.matchedPublished.date))}` : ""}
                <div class="muted" style="font-size:11px;">Matched by ${esc(it.matchedPublished.reason || "title")}: “${esc(it.matchedPublished.title || "")}”</div>
              </div>
              <div style="display:flex;gap:6px;">
                ${it.matchedPublished.url ? `<button type="button" class="btn btn-ghost btn-sm" id="btnDrBannerLive">View Live ↗</button>` : ""}
                <button type="button" class="btn btn-sm card-mini-btn-ok" id="btnDrBannerReconcile">Mark Published ✓</button>
              </div>
            </div>`
          : ""));

    const destChipsHtml = destPresets.map((d) =>
      `<button type="button" class="dest-chip ${compDest.toLowerCase() === d.toLowerCase() ? "active" : ""}" data-dest-preset="${esc(d)}">${esc(d)}</button>`
    ).join("");
    const destDatalistHtml = `<datalist id="completedDestList">${destPresets.map((d) => `<option value="${esc(d)}"></option>`).join("")}</datalist>`;

    const isQueuedDraft = Boolean(
      it.vaultPath
      && (String(it.vaultPath).startsWith("03_Outputs/Substack/Queue/") || String(it.vaultPath).startsWith("03_Outputs/X/Queue/"))
    );
    const canPublishX = Boolean(
      initIsX
      && (it.stage !== "published" || (it.vaultPath && !String(it.vaultPath).startsWith("03_Outputs/X/Published/")))
    );

    $("#drawerBody").innerHTML = `
      ${drawerStatusBanner}
      <label class="field">
        <span>Title</span>
        <input type="text" id="drTitle" value="${esc(it.title)}" />
      </label>
      <label class="field">
        <span>Subtitle / Hook</span>
        <input type="text" id="drSubtitle" value="${esc(it.subtitle || "")}" />
      </label>
      <div class="field-grid-3">
        <label class="field"><span>Stage</span><select id="drStage">${stOpts}</select></label>
        <label class="field"><span>Location</span><select id="drLocation">${locOpts}</select></label>
        <label class="field"><span>Format</span><select id="drFormat">${fOpts}</select></label>
      </div>
      <div class="location-sync-hint hidden" id="drLocationHint"></div>
      <div class="completed-outcome-box ${it.stage === "completed" ? "" : "hidden"}" id="drCompletedFields">
        <div class="field-grid-2">
          <label class="field">
            <span>Outcome / Destination (Optional)</span>
            <input type="text" id="drCompletedDest" list="completedDestList" value="${esc(compDest)}" placeholder="e.g., Shared Directly, Classroom, Website…" />
            ${destDatalistHtml}
          </label>
          <label class="field">
            <span>Completed Date</span>
            <input type="date" id="drCompletedDate" value="${esc(compDate)}" />
          </label>
        </div>
        <div class="dest-chips" id="drDestChips">${destChipsHtml}</div>
      </div>
      <div class="field-grid-3">
        <label class="field"><span>Business Pillar</span><select id="drPillar">${pOpts}</select></label>
        <label class="field ${initIsX || initLoc === "non-substack" ? "hidden" : ""}" id="drSectionField"><span>Substack Section</span><select id="drSection">${sOpts}</select></label>
        <label class="field ${initIsX ? "" : "hidden"}" id="drWorkflowField"><span>X Workflow</span><select id="drWorkflow">${wfOpts}</select></label>
        <label class="field"><span>${esc(lensLabel())}</span><select id="drNdaa">${nOpts}</select></label>
      </div>
      <div class="field-grid-3">
        <label class="field"><span>Target Date</span><input type="date" id="drDate" value="${esc(it.targetDate || "")}" /></label>
        <label class="field"><span>Published Date</span><input type="date" id="drPublishedDate" value="${esc(pubDate)}" /></label>
        <div class="field">
          <label for="drUrl" id="drUrlLabel">${initIsX ? "X Article URL" : "Substack URL"}</label>
          <div class="input-with-action">
            <input type="url" id="drUrl" value="${esc(initUrlVal)}" placeholder="${initIsX ? "https://x.com/..." : "https://yourpublication.substack.com/p/..."}" />
            <button type="button" class="btn btn-sm ${validWebUrl(initUrlVal) ? "btn-primary" : "btn-ghost"}" id="btnDrOpenUrl" title="${validWebUrl(initUrlVal) ? "Open URL in default browser" : "Paste a URL to open directly"}" ${validWebUrl(initUrlVal) ? "" : "disabled"}>Open ↗</button>
          </div>
        </div>
      </div>
      <label class="field">
        <span>Working Outline &amp; Notes</span>
        <textarea id="drNotes" rows="5">${esc(it.notes || "")}</textarea>
      </label>

      <div class="field">
        <span>Anchor Pack Spin-Offs</span>
        <div class="checklist-box" style="display:grid;grid-template-columns:1fr 1fr;gap:6px;">${spinoffChecksHtml}</div>
      </div>

      <div class="field">
        <span>Pre-Publish Checklist (${esc(formatLabel(it.format || (initIsX ? "x-article" : "article")))})</span>
        <div class="checklist-box">${checklistHtml}</div>
      </div>

      <div class="field">
        <span>Vault &amp; Publishing Actions</span>
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          ${it.vaultPath
            ? `<button class="btn btn-sm" id="btnDrOpenVault" title="Open draft in Write">Open Draft in Editor ↗</button>
               <button class="btn btn-ghost btn-sm" id="btnDrPreviewVault">Preview Draft</button>
               ${isQueuedDraft ? `<button class="btn btn-primary btn-sm" id="btnDrPromoteActive" title="Move draft from Queue/ to Active Desk">Move to Active Desk →</button>` : ""}`
            : `<button class="btn btn-primary btn-sm" id="btnDrCreateDraft">${it.sourcePath ? "+ Compile Draft from Source" : "+ Create Vault Draft .md"}</button>`}
          ${it.sourcePath ? `<button class="btn btn-ghost btn-sm" id="btnDrOpenSource">Open Source Seed ↗</button>` : ""}
          ${!initIsX && it.matchedPublished && it.stage !== "published" && it.stage !== "completed"
            ? `<button class="btn btn-primary btn-sm" id="btnDrMarkMatchedPublished" title="Live post found: ${esc(it.matchedPublished.url)}">Mark Published (Live Match) ✓</button>`
            : ""}
          <button type="button" class="btn btn-primary btn-sm" id="btnDrHandoffSubstack" title="Copy formatted HTML draft (frontmatter stripped) to clipboard and open composer — press Ctrl+V to populate">
            ${initIsX
              ? (it.stage === "published" && validWebUrl(initUrlVal)
                ? "Open Live X Article ↗"
                : "Copy Rich X Article &amp; Open X ↗")
              : (it.stage === "published" && isLivePublishedUrl(initUrlVal)
                ? `Open Live ${esc(formatLabel(it.format))} on Substack ↗`
                : (validWebUrl(initUrlVal)
                  ? `Copy Rich ${esc(formatLabel(it.format))} &amp; Open Draft ↗`
                  : `Copy Rich ${esc(formatLabel(it.format))} &amp; Open Substack ↗`))}
          </button>
          <button type="button" class="btn btn-sm ${initIsX ? "" : "hidden"}" id="btnDrHandoffXPromo" title="Extract ## Companion X Promo Post block, copy to clipboard, and open X post composer">Copy Promo Post &amp; Post to X ↗</button>
          ${canPublishX
            ? `<button type="button" class="btn btn-sm card-mini-btn-ok" id="btnDrPublishX" title="Save x_url, set status: published &amp; x_status: published, and move file to 03_Outputs/X/Published/">Publish &amp; Move to X/Published ✓</button>`
            : ""}
          ${initLoc === "substack"
            ? `<button type="button" class="btn btn-ghost btn-sm" id="btnDrAdaptToX" title="Copy-compile this Substack piece into 03_Outputs/X/Queue/ as a cross-post X Article draft">Adapt to X Article →</button>`
            : ""}
        </div>
      </div>
    `;

    const canArchiveDraft = Boolean(
      it.vaultPath
      && (
        (String(it.vaultPath).startsWith("03_Outputs/Substack/") && !String(it.vaultPath).startsWith("03_Outputs/Substack/Published/"))
        || (String(it.vaultPath).startsWith("03_Outputs/X/") && !String(it.vaultPath).startsWith("03_Outputs/X/Published/"))
      )
    );
    const retiredFolderLabel = initIsX ? "04_Archive/Retired_X_Drafts/" : "04_Archive/Retired_Substack_Drafts/";
    $("#drawerFooter").innerHTML = `
      <div style="display:flex;gap:8px;align-items:center;">
        ${canArchiveDraft
          ? `<button class="btn btn-warn btn-sm" id="btnDrArchive" title="Non-destructively set status: archived, move draft to ${esc(retiredFolderLabel)}, log in change-log.md, and remove from Studio">Archive / Retire</button>`
          : `<button class="btn btn-danger btn-sm" id="btnDrRemove" title="Removes card from tracker; never deletes vault files">Remove Card</button>`}
      </div>
      <div style="display:flex;gap:8px;">
        <button class="btn btn-ghost" id="btnDrCancel">Close</button>
        <button class="btn btn-primary" id="btnDrSave">Save Changes</button>
      </div>
    `;

    $("#drawerBackdrop").classList.remove("hidden");
    $("#itemDrawer").classList.remove("hidden");

    const syncDrawerUrlControls = () => {
      const urlVal = validWebUrl($("#drUrl").value);
      const fmtLabel = formatLabel($("#drFormat").value);
      const stageVal = $("#drStage").value;
      const locVal = $("#drLocation")?.value || initLoc;
      const isX = locVal === "x";
      const isPerm = locVal === "non-substack";
      const openUrlBtn = $("#btnDrOpenUrl");
      const handoffBtn = $("#btnDrHandoffSubstack");
      const promoBtn = $("#btnDrHandoffXPromo");
      const secField = $("#drSectionField");
      const wfField = $("#drWorkflowField");
      const urlLbl = $("#drUrlLabel");
      const compBox = $("#drCompletedFields");
      const locHint = $("#drLocationHint");
      const pubOpt = $("#drStage")?.querySelector('option[value="published"]');

      if (pubOpt) {
        pubOpt.disabled = isPerm;
        if (isPerm && stageVal === "published") {
          $("#drStage").value = "completed";
        }
      }
      const effStage = $("#drStage").value;
      if (secField) secField.classList.toggle("hidden", isX || isPerm);
      if (wfField) wfField.classList.toggle("hidden", !isX);
      if (urlLbl) urlLbl.textContent = isX ? "X Article URL" : "Substack URL";
      if ($("#drUrl")) {
        $("#drUrl").placeholder = isX ? "https://x.com/..." : "https://yourpublication.substack.com/p/...";
      }
      if (locHint) {
        if (locVal !== initLoc && it.vaultPath) {
          locHint.classList.remove("hidden");
          if (isPerm) {
            locHint.textContent = "Saving will move the .md file to 05_Knowledge_Base/Permanent Notes/ (card stays tracked in Studio).";
          } else if (isX) {
            locHint.textContent = "Saving will move the .md file to 03_Outputs/X/ and update frontmatter to format: x-article.";
          } else {
            locHint.textContent = "Saving will move the .md file to 03_Outputs/Substack/ for Substack publishing.";
          }
        } else {
          locHint.classList.add("hidden");
          locHint.textContent = "";
        }
      }
      if (compBox) {
        const isComp = effStage === "completed";
        compBox.classList.toggle("hidden", !isComp);
        if (isComp && $("#drCompletedDate") && !$("#drCompletedDate").value) {
          $("#drCompletedDate").value = isoLocalDate(new Date());
        }
      }
      if (openUrlBtn) {
        openUrlBtn.disabled = !urlVal;
        openUrlBtn.classList.toggle("btn-primary", !!urlVal);
        openUrlBtn.classList.toggle("btn-ghost", !urlVal);
        openUrlBtn.title = urlVal ? `Open in default browser: ${urlVal}` : "Paste a URL to open directly";
      }
      if (promoBtn) {
        promoBtn.classList.toggle("hidden", !isX);
      }
      if (handoffBtn) {
        handoffBtn.classList.toggle("hidden", isPerm);
        if (isX) {
          if (effStage === "published" && urlVal) {
            handoffBtn.textContent = "Open Live X Article ↗";
            handoffBtn.title = `Open live X Article (${urlVal})`;
          } else {
            handoffBtn.textContent = "Copy Rich X Article & Open X ↗";
            handoffBtn.title = "Copy clean X Article HTML (frontmatter, comments & promo stripped; tables converted to lists) and open X Articles composer";
          }
        } else if (effStage === "published" && isLivePublishedUrl(urlVal)) {
          handoffBtn.textContent = `Open Live ${fmtLabel} on Substack ↗`;
          handoffBtn.title = `Open live post on Substack (${urlVal})`;
        } else if (urlVal) {
          handoffBtn.textContent = `Copy Rich ${fmtLabel} & Open Draft ↗`;
          handoffBtn.title = "Copy formatted HTML draft (frontmatter stripped) to clipboard and open your Substack draft — press Ctrl+V to populate";
        } else {
          handoffBtn.textContent = `Copy Rich ${fmtLabel} & Open Substack ↗`;
          handoffBtn.title = "Copy formatted HTML draft (frontmatter stripped) to clipboard and open Substack composer — press Ctrl+V to populate";
        }
      }
    };

    const syncDestChipHighlight = () => {
      const cur = ($("#drCompletedDest")?.value || "").trim().toLowerCase();
      $("#drDestChips")?.querySelectorAll("[data-dest-preset]").forEach((btn) => {
        btn.classList.toggle("active", btn.dataset.destPreset.toLowerCase() === cur);
      });
    };

    const collectAndSave = async (extra = {}) => {
      const checklist = {};
      $("#drawerBody").querySelectorAll(".dr-chk").forEach((c) => {
        if (c.checked) checklist[c.dataset.cidx] = true;
      });
      const spinoffs = {};
      $("#drawerBody").querySelectorAll(".dr-spinoff").forEach((c) => {
        if (c.checked) spinoffs[c.dataset.skey] = true;
      });
      const chosenLoc = $("#drLocation")?.value || initLoc;
      const isX = chosenLoc === "x";
      const normalizedUrl = normalizeUrl($("#drUrl").value);
      const payload = {
        id: itemId,
        title: $("#drTitle").value.trim() || it.title,
        subtitle: $("#drSubtitle").value.trim(),
        stage: $("#drStage").value,
        location: chosenLoc,
        workflow: $("#drWorkflow")?.value || it.workflow || "write-first",
        format: $("#drFormat").value,
        pillar: $("#drPillar").value,
        section: isX ? "X Articles" : $("#drSection").value,
        ndaa: $("#drNdaa").value,
        targetDate: $("#drDate").value,
        publishedDate: $("#drPublishedDate")?.value || "",
        completedDate: $("#drCompletedDate")?.value || "",
        completedDestination: ($("#drCompletedDest")?.value || "").trim(),
        notes: $("#drNotes").value,
        checklist,
        spinoffs,
        ...extra,
      };
      if (isX) {
        payload.xUrl = normalizedUrl;
      } else {
        payload.substackUrl = normalizedUrl;
      }
      const res = await apiPost("/api/items/update", payload);
      if (res.item?.id && res.item.id !== itemId) {
        itemId = res.item.id;
        activeDrawerId = res.item.id;
      }
      if (res.relocated) {
        const destToast = chosenLoc === "non-substack"
          ? "05_Knowledge_Base/Permanent Notes/"
          : (chosenLoc === "x" ? "03_Outputs/X/" : "03_Outputs/Substack/");
        showToast(`Saved & moved file to ${destToast}`);
      } else {
        showToast("Saved changes");
      }
      await refreshState(false);
    };

    $("#drUrl").addEventListener("input", syncDrawerUrlControls);
    $("#drFormat").addEventListener("change", syncDrawerUrlControls);
    $("#drStage").addEventListener("change", syncDrawerUrlControls);
    $("#drLocation")?.addEventListener("change", () => {
      const loc = $("#drLocation").value;
      if (loc === "non-substack" && $("#drFormat")) {
        $("#drFormat").value = "note";
      } else if (loc === "x" && $("#drFormat")) {
        $("#drFormat").value = "x-article";
      } else if (loc === "substack" && $("#drFormat")?.value === "x-article") {
        $("#drFormat").value = "article";
      }
      syncDrawerUrlControls();
    });
    $("#drCompletedDest")?.addEventListener("input", syncDestChipHighlight);
    $("#drDestChips")?.querySelectorAll("[data-dest-preset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const inp = $("#drCompletedDest");
        if (!inp) return;
        inp.value = inp.value.trim().toLowerCase() === btn.dataset.destPreset.toLowerCase() ? "" : btn.dataset.destPreset;
        syncDestChipHighlight();
      });
    });
    syncDrawerUrlControls();
    syncDestChipHighlight();
    $("#btnDrOpenUrl").addEventListener("click", () => {
      const u = validWebUrl($("#drUrl").value);
      if (u) openExternal(u);
    });
    $("#btnDrSave").addEventListener("click", async () => {
      await collectAndSave();
      closeDrawer();
    });
    $("#btnDrCancel").addEventListener("click", closeDrawer);
    $("#btnDrRemove")?.addEventListener("click", async () => {
      await apiPost("/api/items/remove", { id: itemId });
      showToast("Removed from pipeline (vault files untouched)");
      closeDrawer();
      await refreshState(false);
    });
    $("#btnDrArchive")?.addEventListener("click", async () => {
      const ok = window.confirm(
        `Archive and retire "${it.title}"?\n\n` +
        "This will:\n" +
        "• Set status: archived in the note's YAML frontmatter\n" +
        `• Move the file to ${retiredFolderLabel}\n` +
        "• Log the move in 00_Context/change-log.md\n" +
        "• Remove the card from bnleez Press\n\n" +
        "No files are deleted."
      );
      if (!ok) return;
      try {
        const res = await apiPost("/api/items/archive", { id: itemId });
        showToast(res.moved ? `Archived to ${retiredFolderLabel}` : "Retired from bnleez Press");
        closeDrawer();
        await refreshState(false);
      } catch {
        showToast("Could not archive draft");
      }
    });
    $("#btnDrHandoffSubstack")?.addEventListener("click", () => {
      const locVal = $("#drLocation")?.value || initLoc;
      const urlVal = validWebUrl($("#drUrl").value);
      if (locVal === "x") {
        if ($("#drStage").value === "published" && urlVal) {
          openExternal(urlVal);
          return;
        }
        handoffToX(it, {
          title: $("#drTitle").value,
          subtitle: $("#drSubtitle").value,
          notes: $("#drNotes").value,
          xUrl: $("#drUrl").value,
        });
        return;
      }
      if ($("#drStage").value === "published" && isLivePublishedUrl(urlVal)) {
        openExternal(urlVal);
        return;
      }
      handoffToSubstack(it, {
        title: $("#drTitle").value,
        subtitle: $("#drSubtitle").value,
        notes: $("#drNotes").value,
        format: $("#drFormat").value,
        substackUrl: $("#drUrl").value,
      });
    });
    $("#btnDrHandoffXPromo")?.addEventListener("click", () => {
      handoffXPromo(it, {
        title: $("#drTitle").value,
        subtitle: $("#drSubtitle").value,
        xUrl: $("#drUrl").value,
      });
    });
    $("#btnDrPublishX")?.addEventListener("click", async () => {
      await collectAndSave();
      const res = await publishXItem(
        itemId,
        normalizeUrl($("#drUrl").value),
        $("#drPublishedDate")?.value || ""
      );
      if (res?.ok) closeDrawer();
    });
    $("#btnDrAdaptToX")?.addEventListener("click", async () => {
      await adaptToXArticle({ id: itemId });
    });
    $("#btnDrOpenVault")?.addEventListener("click", () => openExternal(it.vaultPath, { app: "write" }));
    $("#btnDrPreviewVault")?.addEventListener("click", () => openNotePreview(it.vaultPath, it.title));
    $("#btnDrOpenSource")?.addEventListener("click", () => openExternal(it.sourcePath));
    $("#btnDrPromoteActive")?.addEventListener("click", async () => {
      await apiPost("/api/items/promote-active", { id: itemId });
      showToast(initIsX ? "Moved draft to Active Desk (03_Outputs/X/)" : "Moved draft to Active Desk (03_Outputs/Substack/)");
      await refreshState(false);
      openDrawer(itemId);
    });
    $("#btnDrMarkMatchedPublished")?.addEventListener("click", async () => {
      if (!it.matchedPublished?.url) return;
      $("#drUrl").value = it.matchedPublished.url;
      $("#drStage").value = "published";
      if (it.matchedPublished.date && $("#drPublishedDate")) $("#drPublishedDate").value = it.matchedPublished.date;
      await collectAndSave({
        stage: "published",
        substackUrl: it.matchedPublished.url,
        publishedDate: it.matchedPublished.date || "",
      });
      showToast("Marked published & synced upstream source page");
      closeDrawer();
    });
    $("#btnDrReopen")?.addEventListener("click", async () => {
      const targetStage = (
        itemLocation(it) === "non-substack"
        || String(it.vaultPath || "").startsWith("03_Outputs/Substack/Queue/")
        || String(it.vaultPath || "").startsWith("03_Outputs/X/Queue/")
      ) ? "outline" : "drafting";
      $("#drStage").value = targetStage;
      await collectAndSave({ stage: targetStage });
      showToast(`Reopened to ${STAGE_META[targetStage]?.label || targetStage}`);
      openDrawer(itemId);
    });
    $("#btnDrBannerLive")?.addEventListener("click", () => {
      const targetUrl = liveUrl || validWebUrl(it.matchedPublished?.url);
      if (targetUrl) openExternal(targetUrl);
    });
    $("#btnDrBannerReconcile")?.addEventListener("click", async () => {
      if (!it.matchedPublished) return;
      await reconcileItems([{ id: it.id, url: it.matchedPublished.url, date: it.matchedPublished.date }]);
      closeDrawer();
    });
    $("#btnDrCreateDraft")?.addEventListener("click", async () => {
      await collectAndSave({ createVaultDraft: true });
      openDrawer(itemId);
    });
    $("#drawerBody").querySelectorAll(".dr-chk, .dr-spinoff").forEach((chk) => {
      chk.addEventListener("change", () => {
        chk.closest(".checklist-item").classList.toggle("done", chk.checked);
      });
    });
  }

  function closeDrawer() {
    activeDrawerId = null;
    $("#drawerBackdrop").classList.add("hidden");
    $("#itemDrawer").classList.add("hidden");
  }

  async function openNotePreview(path, title) {
    previewFilePath = path;
    $("#previewTitle").textContent = title || "Note";
    $("#previewContent").textContent = "Loading…";
    $("#modalBackdrop").classList.remove("hidden");
    $("#notePreviewModal").classList.remove("hidden");
    try {
      const res = await apiGet(`/api/note?path=${encodeURIComponent(path)}`);
      $("#previewContent").textContent = res.content || "(empty file)";
    } catch {
      $("#previewContent").textContent = "Could not load note content.";
    }
  }

  function closeModals() {
    $("#modalBackdrop").classList.add("hidden");
    $("#newItemModal").classList.add("hidden");
    $("#notePreviewModal").classList.add("hidden");
  }

  function openNewModal(preset = {}) {
    $("#newItemForm").reset();
    $("#newCreateVaultDraft").checked = true;
    if (preset.targetDate) $("#newTargetDate").value = preset.targetDate;
    if (preset.stage) $("#newStage").value = preset.stage;
    if (preset.location && $("#newLocation")) $("#newLocation").value = preset.location;
    syncNewLocationLabel();
    const btn = $("#btnNewOpenUrl");
    if (btn) {
      btn.disabled = true;
      btn.classList.remove("btn-primary");
      btn.classList.add("btn-ghost");
    }
    $("#modalBackdrop").classList.remove("hidden");
    $("#newItemModal").classList.remove("hidden");
    setTimeout(() => $("#newTitle").focus(), 40);
  }

  function renderAll() {
    if (!state) return;
    try {
      const host = new URL(state.publicationUrl || "").hostname.replace(/^www\./, "");
      if (host) {
        document.title = `bnleez Press — ${host}`;
        const subEl = $("#pubSubtitle");
        if (subEl) subEl.textContent = host;
      }
    } catch {
      // keep default title/subtitle
    }
    const xProfBtn = $("#btnOpenXProfile");
    if (xProfBtn) {
      const xProf = validWebUrl(state.xProfileUrl);
      xProfBtn.classList.toggle("hidden", !xProf);
      if (xProf) xProfBtn.dataset.xProfileHref = xProf;
    }
    populateFilterSelects();
    renderKpis();
    renderPipeline();
    renderBrain();
    renderPublished();
    renderTaxonomy();
  }

  async function refreshState(force = false) {
    const btn = $("#btnSync");
    btn.textContent = "↻ Syncing…";
    try {
      state = await apiGet(force ? "/api/state?force=1" : "/api/state");
      renderAll();
      if (state.autoReconciled?.length > 0) {
        const first = state.autoReconciled[0];
        const msg = state.autoReconciled.length === 1
          ? `Auto-marked "${first.liveTitle || first.title}" as Published${first.date ? ` (${shortDate(first.date)})` : ""}`
          : `Auto-marked ${state.autoReconciled.length} articles as Published from Substack`;
        showToast(msg);
      } else if (force) {
        showToast("Synced Open Brain & Substack");
      }
    } catch {
      showToast("Error loading bnleez Press state");
    } finally {
      btn.textContent = "↻ Sync";
    }
  }

  // ---- Wire Global Controls ----
  $$(".tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      activeView = tab.dataset.view;
      $$(".tab").forEach((t) => t.classList.toggle("active", t === tab));
      $$(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${activeView}`));
    });
  });

  $$(".mode-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      pipeMode = btn.dataset.pipeMode;
      localStorage.setItem("bnleezPressPipeMode", pipeMode);
      renderPipeline();
    });
  });

  $("#btnTogglePublished")?.addEventListener("click", () => {
    showPublishedInStudio = !showPublishedInStudio;
    localStorage.setItem("bnleezPressShowPublished", showPublishedInStudio ? "1" : "0");
    renderPipeline();
  });

  $("#btnToggleCompleted")?.addEventListener("click", () => {
    showCompletedInStudio = !showCompletedInStudio;
    localStorage.setItem("bnleezPressShowCompleted", showCompletedInStudio ? "1" : "0");
    renderPipeline();
  });

  $("#btnSync").addEventListener("click", () => refreshState(true));
  $("#btnNewItem").addEventListener("click", () => openNewModal());
  $("#btnCloseModal").addEventListener("click", closeModals);
  $("#btnCancelModal").addEventListener("click", closeModals);
  $("#btnClosePreview").addEventListener("click", closeModals);
  $("#modalBackdrop").addEventListener("click", closeModals);
  $("#btnPreviewOpenObsidian").addEventListener("click", () => openExternal(previewFilePath));
  $("#btnCloseDrawer").addEventListener("click", closeDrawer);
  $("#drawerBackdrop").addEventListener("click", closeDrawer);

  // Substack quick dropdown
  $("#btnSubstackMenu").addEventListener("click", (e) => {
    e.stopPropagation();
    $("#substackDropdown").classList.toggle("hidden");
  });
  $("#substackDropdown").querySelectorAll("[data-open]").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("#substackDropdown").classList.add("hidden");
      openExternal(btn.dataset.open);
    });
  });
  $("#substackDropdown").querySelectorAll("[data-open-pub]").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("#substackDropdown").classList.add("hidden");
      const base = (state?.publicationUrl || "https://substack.com").replace(/\/+$/, "");
      openExternal(`${base}${btn.dataset.openPub}`);
    });
  });
  $("#btnOpenXProfile")?.addEventListener("click", () => {
    $("#substackDropdown").classList.add("hidden");
    const href = $("#btnOpenXProfile")?.dataset.xProfileHref || validWebUrl(state?.xProfileUrl);
    if (href) openExternal(href);
  });
  document.addEventListener("click", () => $("#substackDropdown").classList.add("hidden"));

  // Filters
  ["#pipeSearch", "#pipePillar", "#pipeSection", "#pipeFormat", "#pipeLocation", "#pipeNdaa"].forEach((id) => {
    $(id).addEventListener("input", renderPipeline);
    $(id).addEventListener("change", renderPipeline);
  });
  ["#brainSearch", "#brainSource", "#brainLocation", "#brainPillar", "#brainFormat"].forEach((id) => {
    $(id)?.addEventListener("input", renderBrain);
    $(id)?.addEventListener("change", renderBrain);
  });
  ["#pubSearch", "#pubChannel", "#pubPillar", "#pubSection", "#pubFormat"].forEach((id) => {
    $(id)?.addEventListener("input", renderPublished);
    $(id)?.addEventListener("change", renderPublished);
  });

  // Gemini Pro filter bar controls across all 3 scopes
  ["pipeline", "brain", "published"].forEach((scope) => {
    document.querySelector(`[data-gem-run="${scope}"]`)?.addEventListener("click", () => runGeminiFilter(scope));
    document.querySelector(`[data-gem-clear="${scope}"]`)?.addEventListener("click", () => clearGeminiScope(scope));
    document.querySelector(`[data-gem-save="${scope}"]`)?.addEventListener("click", () => saveCurrentPreset(scope));
    $(`#gemInput-${scope}`)?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        runGeminiFilter(scope);
      }
    });
  });

  $("#btnResetDismissed").addEventListener("click", async () => {
    await apiPost("/api/brain/reset-dismissed", {});
    showToast("Restored dismissed suggestions");
    await refreshState(true);
  });

  $("#btnAddPillar").addEventListener("click", async () => {
    const next = [...(state.pillars || []), {
      id: `pillar-${Date.now()}`,
      name: "New Pillar",
      color: "#fab387",
      description: "",
      weeklyTarget: 1,
    }];
    await apiPost("/api/taxonomy", { pillars: next });
    await refreshState(false);
  });

  $("#btnAddSection").addEventListener("click", async () => {
    const next = [...(state.sections || []), {
      id: `section-${Date.now()}`,
      name: "New Section",
      substackSectionId: null,
      color: "#89dceb",
      description: "",
    }];
    await apiPost("/api/taxonomy", { sections: next });
    await refreshState(false);
  });

  $("#newSubstackUrl").addEventListener("input", () => {
    const u = validWebUrl($("#newSubstackUrl").value);
    const btn = $("#btnNewOpenUrl");
    if (!btn) return;
    btn.disabled = !u;
    btn.classList.toggle("btn-primary", !!u);
    btn.classList.toggle("btn-ghost", !u);
    btn.title = u ? `Open in default browser: ${u}` : "Paste a Substack URL to open directly";
  });
  $("#btnNewOpenUrl").addEventListener("click", () => {
    const u = validWebUrl($("#newSubstackUrl").value);
    if (u) openExternal(u);
  });

  const syncNewLocationLabel = () => {
    const lbl = $("#newCreateVaultLabel");
    const loc = $("#newLocation")?.value || "substack";
    const isX = loc === "x";
    const isPerm = loc === "non-substack";
    if (isPerm && $("#newFormat")) {
      $("#newFormat").value = "note";
    } else if (isX && $("#newFormat")) {
      $("#newFormat").value = "x-article";
    } else if (loc === "substack" && $("#newFormat")?.value === "x-article") {
      $("#newFormat").value = "article";
    }
    $("#newSectionField")?.classList.toggle("hidden", isX || isPerm);
    $("#newWorkflowField")?.classList.toggle("hidden", !isX);
    const urlLbl = $("#newUrlLabel");
    if (urlLbl) urlLbl.textContent = isX ? "X Article URL (optional)" : "Substack Draft URL (optional)";
    if ($("#newSubstackUrl")) {
      $("#newSubstackUrl").placeholder = isX ? "https://x.com/..." : "https://yourpublication.substack.com/publish/post/...";
    }
    if (!lbl) return;
    if (isPerm) {
      lbl.innerHTML = 'Also create a Permanent Note in <code>05_Knowledge_Base/Permanent Notes/</code> with YAML frontmatter';
    } else if (isX) {
      lbl.innerHTML = 'Also create an X Article draft in <code>03_Outputs/X/</code> (or <code>Queue/</code>) with YAML frontmatter';
    } else {
      lbl.innerHTML = 'Also create a structured Markdown draft in <code>03_Outputs/Substack/</code> with YAML frontmatter';
    }
  };
  $("#newLocation")?.addEventListener("change", syncNewLocationLabel);

  $("#newItemForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const newLoc = $("#newLocation")?.value || "substack";
      const isX = newLoc === "x";
      const urlVal = normalizeUrl($("#newSubstackUrl").value);
      const res = await apiPost("/api/items", {
        title: $("#newTitle").value.trim(),
        subtitle: $("#newSubtitle").value.trim(),
        stage: $("#newStage").value,
        location: newLoc,
        workflow: $("#newWorkflow")?.value || "write-first",
        format: $("#newFormat").value,
        pillar: $("#newPillar").value,
        section: isX ? "X Articles" : $("#newSection").value,
        ndaa: $("#newNdaa").value,
        targetDate: $("#newTargetDate").value,
        substackUrl: isX ? "" : urlVal,
        xUrl: isX ? urlVal : "",
        notes: $("#newNotes").value.trim(),
        createVaultDraft: $("#newCreateVaultDraft").checked,
      });
      closeModals();
      const destLabel = newLoc === "non-substack"
        ? "05_Knowledge_Base/Permanent Notes/"
        : (isX ? "03_Outputs/X/" : "03_Outputs/Substack/");
      showToast($("#newCreateVaultDraft").checked ? `Created note in ${destLabel}` : "Added to pipeline");
      await refreshState(false);
      if (res.item?.id) openDrawer(res.item.id);
    } catch {
      showToast("Could not create item");
    }
  });

  // Keyboard shortcuts
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closeModals();
      closeDrawer();
      $("#substackDropdown").classList.add("hidden");
      return;
    }
    const tag = (e.target?.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select") return;
    if (e.key === "n" || e.key === "N") {
      e.preventDefault();
      openNewModal();
    } else if (e.key === "r" || e.key === "R") {
      refreshState(true);
    }
  });

  refreshState(false);
})();
