# arxiv-sanity-lite-modern

A lightweight arxiv paper recommender. Fetches new papers daily from the arxiv API, lets you tag papers of interest, and trains a logistic regression classifier over TF-IDF features of paper abstracts to surface personalized recommendations for each of your tags.

Originally developed by [@karpathy](https://twitter.com/karpathy). This is a modernized fork maintained by R — with a fully redesigned UI: two-panel app shell, dark mode, command palette, and Inter typography.

---

## What it does

- Periodically fetches new CS/AI/ML papers from arxiv across configurable categories
- Full-text search over titles, authors, and abstracts using an inverted index
- Tag papers to train per-tag recommendation models (one per tag, trained on demand)
- Delete tags you no longer need
- Rank papers by recency, recommendation score, similarity to a specific paper, or randomly
- Filter results by time window (last 1 / 6 / 12 / 24 / 48 / 72 / 96 hours)
- Hide papers you have already tagged to focus on new discoveries
- **Download any paper as Markdown** — fetches the arxiv LaTeX source, converts via pandoc; math preserved as `$...$`, figures saved alongside the `.md` file
- Optional daily email digests of top recommendations via SendGrid
- Optional paper thumbnail previews (requires ImageMagick)

**Indexed categories:** cs.CV · cs.LG · cs.CL · cs.AI · cs.NE · stat.ML · cs.HC · cs.IR

---

## Requirements

- Python 3.11+
- [uv](https://github.com/astral-sh/uv) (recommended) or pip
- ImageMagick (`convert`, `montage`) — only for thumbnail generation

---

## Quick start

**1. Install dependencies**

```bash
uv sync
```

**2. Create the data directory**

All databases and feature files live here. Must exist before first run.

```bash
mkdir -p data
```

**3. (Recommended) Generate a persistent secret key**

Without this, sessions are signed with a default dev key and will be invalidated on every restart.

```bash
python -c "import secrets; print(secrets.token_urlsafe(16))" > secret_key.txt
```

**4. Run**

```bash
bash run.sh
```

This fetches papers, recomputes features if anything changed, then starts the web server. Open [http://127.0.0.1:5000](http://127.0.0.1:5000).

---

## Running the server

`run.sh` handles all three steps in sequence:

```
[1/3] Fetch new papers from arxiv API    → arxiv_daemon.py
[2/3] Recompute TF-IDF features          → compute.py  (skipped if no new papers)
[3/3] Start web server                   → gunicorn + serve.py
```

**Environment variable overrides:**

```bash
HOST=0.0.0.0 PORT=8080 WORKERS=4 bash run.sh
```

| Variable  | Default       | Description                          |
|-----------|---------------|--------------------------------------|
| `HOST`    | `127.0.0.1`   | Bind address (`0.0.0.0` for public)  |
| `PORT`    | `5000`        | Port to listen on                    |
| `WORKERS` | `2`           | Number of gunicorn worker processes  |

**Development mode** (auto-reload on file changes):

```bash
uv run flask --app serve run --debug
```

---

## Running steps individually

**Fetch papers only:**

```bash
uv run arxiv_daemon.py --num 2000
# exits 0 if new papers were found, 1 if nothing changed
```

| Argument        | Default | Description                                                                 |
|-----------------|---------|-----------------------------------------------------------------------------|
| `--num`         | `100`   | Maximum number of papers to fetch                                           |
| `--start`       | `0`     | Start offset into the arxiv API result list                                 |
| `--break-after` | `3`     | Stop early after this many consecutive batches with no new papers; `0` = disabled |

**Recompute TF-IDF features:**

```bash
uv run compute.py
```

| Argument      | Default   | Description                                                          |
|---------------|-----------|----------------------------------------------------------------------|
| `--num`       | `20000`   | Maximum number of TF-IDF vocabulary features to keep                |
| `--min_df`    | `5`       | Ignore terms that appear in fewer than this many documents           |
| `--max_df`    | `0.1`     | Ignore terms that appear in more than this fraction of documents     |
| `--max_docs`  | `-1`      | Cap the number of documents used to train the vectorizer; `-1` = all|

**Send recommendation emails** (requires SendGrid — see [Email setup](#email-setup)):

```bash
uv run send_emails.py
```

**Generate paper thumbnails** (requires ImageMagick):

```bash
uv run thumb_daemon.py
```

**Download a paper's LaTeX source as Markdown** (requires `pandoc` — `brew install pandoc`):

```bash
uv run paper_dl.py 2301.00001            # download + convert a single paper
uv run paper_dl.py 2301.00001 --force    # re-download even if already done
uv run paper_dl.py --list                # list all converted papers
uv run paper_dl.py --all                 # batch-download papers from last week (default)
uv run paper_dl.py --all --date-range 2w # last 2 weeks
uv run paper_dl.py --all --date-range 3m # last 3 months
uv run paper_dl.py --all --force         # re-convert everything in range
```

| Argument        | Default | Description                                                      |
|-----------------|---------|------------------------------------------------------------------|
| `--all`         | off     | Batch-download all not-yet-converted papers in the date range    |
| `--date-range`  | `1w`    | How far back to look: `Xw` (weeks) or `Xm` (months)             |
| `--sleep`       | `2`     | Seconds to wait between downloads (be polite to arxiv)           |
| `--force`       | off     | Re-download and re-convert even if `paper.md` already exists     |

Output is saved to `data/papers/<pid>/paper.md` with figures in `data/papers/<pid>/figures/`.
The web UI exposes a **"↓ md"** button on every paper card that calls `GET /download/<pid>`.

---

## Automated updates with cron

To keep the database fresh, run `arxiv_daemon.py` + `compute.py` on a schedule. Example crontab (every 30 minutes):

```cron
*/30 * * * * cd /path/to/arxiv-sanity-lite-modern && uv run arxiv_daemon.py --num 2000 && uv run compute.py
```

Since `compute.py` is skipped when there are no new papers, the overhead on empty runs is minimal.

---

## Authentication

arxiv-sanity-lite uses **passwordless accounts**. Log in with any username — the username is the account. Share it with others to share a tag library, or keep it private by choosing something unique.

Sessions are signed cookies. Persistence across restarts requires a `secret_key.txt` file (see Quick start).

---

## Configuring categories

The set of arxiv categories to index is a single line in `arxiv_daemon.py`:

```python
q = 'cat:cs.CV+OR+cat:cs.LG+OR+cat:cs.CL+OR+cat:cs.AI+OR+cat:cs.NE+OR+cat:stat.ML+OR+cat:cs.HC+OR+cat:cs.IR'
```

Replace or extend with any valid [arxiv category identifier](https://arxiv.org/category_taxonomy). Run `arxiv_daemon.py` and `compute.py` after changing this to populate the new categories.

---

## Email setup

1. Create a free [SendGrid](https://sendgrid.com) account and obtain an API key.
2. Save the key to a file:
   ```bash
   echo "SG.your-key-here" > sendgrid_api_key.txt
   ```
3. Users register their email address from the `/profile` page.
4. Run the mailer:
   ```bash
   uv run send_emails.py --time-delta 3 --num-recommendations 20
   ```

| Argument                | Default | Description                                  |
|-------------------------|---------|----------------------------------------------|
| `--num-recommendations` | `20`    | Max recommendations per email                |
| `--time-delta`          | `3`     | Only include papers from the last N days      |
| `--dry-run 1`           | off     | Render emails without sending them           |
| `--user <name>`         | all     | Restrict to a single user (for debugging)    |

---

## Architecture

### Data pipeline

```
arxiv API
    │
    ▼
arxiv_daemon.py  ──→  data/papers.db   (raw paper JSON, zlib-compressed)
                 ──→  data/metas.db    (pid + timestamp, proper SQLite table)
    │
    ▼
compute.py       ──→  data/features.p  (sparse float32 TF-IDF matrix + vocab)
    │
    ▼
serve.py         ──→  Flask web server (loads features into memory, ranks on demand)
```

### Storage (`data/` directory)

| File          | Contents                                                                 |
|---------------|--------------------------------------------------------------------------|
| `papers.db`   | SQLite — `papers` table, zlib-compressed pickle blobs (full paper JSON)  |
| `metas.db`    | SQLite — `metas(pid TEXT, time REAL)` — fast time-sorted queries         |
| `dict.db`     | SQLite — `tags`, `last_active`, `email` tables per user                  |
| `features.p`  | Pickle — `{pids, x, vocab, idf}` where `x` is a sparse float32 matrix   |

`metas.db` is a dedicated SQLite table (not a SqliteDict blob) so that `ORDER BY time DESC` runs natively in C rather than unpickling every row in Python. On first run after upgrading from the original project, existing metas are migrated automatically.

### TF-IDF vectorizer (`compute.py`)

- **20,000 features** by default (tunable with `--num`)
- **Unigrams + bigrams** (`ngram_range=(1, 2)`) over title, abstract, and author fields
- Sublinear TF scaling, L2-normalised, English stop words removed
- Saved as a sparse `float32` matrix — memory-efficient for large corpora

### Web server (`serve.py`)

**Routes**

| Route       | Description                                    |
|-------------|------------------------------------------------|
| `/`         | Main paper feed — all ranking modes            |
| `/inspect`  | Per-paper TF-IDF weight breakdown              |
| `/profile`  | Login / logout / email registration            |
| `/stats`    | Database stats (paper count, date range, recent ingestion counts) |
| `/about`    | About page                                     |

**Ranking modes**

| Mode     | Description                                                    |
|----------|----------------------------------------------------------------|
| `time`   | Most recently published papers first                           |
| `search` | Inverted index query over title, authors, abstract             |
| `tags`   | LogisticRegression score across all of the user's tags         |
| `pid`    | Nearest-neighbour similarity to a specific paper               |
| `random` | Shuffled — useful for discovery                                |

**URL query parameters (main feed)**

| Parameter     | Values / default   | Description                                              |
|---------------|--------------------|----------------------------------------------------------|
| `rank`        | `time` (default)   | Ranking mode: `time`, `search`, `tags`, `pid`, `random`  |
| `q`           | —                  | Search query string (sets `rank=search` automatically)   |
| `tags`        | —                  | Tag name(s), comma-separated, or `all`                   |
| `pid`         | —                  | Paper ID for nearest-neighbour ranking                   |
| `time_filter` | —                  | Show papers from last N days (1 / 0.25 / 0.5 / 1 / 2 / 3 / 4) |
| `skip_have`   | `no`               | Set to `yes` to hide already-tagged papers               |
| `svm_c`       | `0.01`             | LogisticRegression regularization strength (lower = stronger) |
| `page_number` | `1`                | Page number (25 papers per page)                         |

**In-memory caches** (all invalidated automatically on file mtime changes)

| Cache          | Keyed by                      | Invalidated when          |
|----------------|-------------------------------|---------------------------|
| Feature matrix | `features.p` mtime            | New `compute.py` run      |
| Sorted metas   | `metas.db` mtime              | New `arxiv_daemon.py` run |
| Search index   | `papers.db` mtime             | New papers fetched        |
| Rank results   | `(user, tags_fingerprint, C)` | User edits tags           |
| Thumbnail set  | `static/thumb/` mtime         | New thumbnails generated  |

**Classifier:** `LogisticRegression(C=0.01, max_iter=1000, solver='lbfgs', n_jobs=-1)` — uses multithreaded BLAS, which is significantly faster than the original `LinearSVC` on Apple Silicon.

**Search:** Inverted index `{word: {pid: score}}` built from titles, authors, and abstracts. Scoring weights: title tokens ×20, author tokens ×10, abstract tokens up to ×3. Lookup is O(k×m) where k = query terms and m = average posting list length, vs O(n) full scan in the original.

### Paper download pipeline (`paper_dl.py`)

Converts any indexed paper from arxiv LaTeX source to Markdown in four steps:

```
arxiv.org/src/<pid>   (tar.gz of LaTeX source)
        │
        ▼
  unpack archive      (handles tar.gz, plain tar, bare .tex, gzip-only)
        │
        ▼
  detect root .tex    (scores on \documentclass + \begin{document} + file size)
        │
        ▼
  pandoc conversion   → data/papers/<pid>/paper.md
                        data/papers/<pid>/figures/   (images referenced inline)
```

**Why LaTeX source and not PDF?** arxiv provides the full LaTeX source for nearly all modern papers. Converting LaTeX → Markdown via pandoc preserves:
- Mathematical equations as `$...$` / `$$...$$` (MathJax-compatible, readable by LLMs)
- Section headings, lists, tables
- Figure references with extracted image files at relative paths
- Bibliography entries

PDF → Markdown would lose all of the above for multi-column academic layouts.

**Output format** — `paper.md` is a self-contained Markdown file. Open the `data/papers/<pid>/` folder in Obsidian, Typora, or any Markdown viewer to see figures rendered inline. Feed `paper.md` to any LLM for summarisation.

### Frontend

Jinja2 templates in `templates/`, styles in `static/style.css`. No framework, no build step.

**Layout — two-panel app shell**

- Fixed 220px dark sidebar: logo, search trigger, nav links, user tag list, theme toggle
- Scrollable content area fills the rest; `margin-left` on `.main` — no JS needed for layout
- Mobile (≤768px): sidebar collapses off-canvas, hamburger button + backdrop overlay

**Theming**

- `oklch()` color system — perceptually uniform, easy to adjust hue/chroma across the full palette
- `data-theme="light|dark"` on `<html>`, toggled by the sidebar footer button and persisted to `localStorage`
- Theme attribute set by an inline `<script>` in `<head>` before CSS parses — no flash of unstyled content
- Inter loaded from Google Fonts with `font-display: swap`

**Command palette (⌘K / Ctrl+K)**

- Full-screen overlay with blur backdrop and slide-in animation
- Submits to `/?q=…` on Enter; also exposes quick-access links (Recommended, Recent, Random)
- Closes on Escape or clicking the backdrop

**Paper cards**

- Borderless ruled list: `gap: 1px` between cards, container background acts as divider
- Abstracts clamped to 3 lines with CSS `-webkit-line-clamp`; click to expand in-place
- Tag add/remove via `fetch()` — no page reloads
- Classifier weight chips (positive/negative) togglable in the feed

**JS**

- `static/paper_list.js` — vanilla ES6, ~260 lines
  - `renderSidebarTags()` populates the sidebar tag list from the page-injected `TAGS` array
  - `renderPaperList()` renders cards from the page-injected `PAPERS` array
  - Pagination via `URLSearchParams`

---

## What changed from the original

| Area             | Original                                    | This fork                                   |
|------------------|---------------------------------------------|---------------------------------------------|
| Classifier       | `LinearSVC`                                 | `LogisticRegression(n_jobs=-1)`             |
| Metas storage    | SqliteDict pickle blobs                     | Proper `sqlite3` table — native SQL sorts   |
| Search           | O(n) full scan + substring `.count()`       | Inverted index, word-boundary tokenization  |
| Ranking cache    | None — retrained on every request           | In-memory cache keyed by tags fingerprint   |
| Frontend JS      | React 16 + Babel CDN (in-browser transpile) | Vanilla ES6, ~260 lines                     |
| UI               | Single-column, flat stylesheet              | Two-panel app shell, dark mode, ⌘K palette  |
| Color system     | Plain hex values                            | `oklch()` — perceptually uniform, themeable |
| Typography       | System UI stack                             | Inter (Google Fonts) + system UI fallback   |
| HTTP client      | `urllib.request` / `requests`               | `httpx`                                     |
| File I/O         | `os.path` strings                           | `pathlib.Path` throughout                   |
| Server           | Flask dev server                            | gunicorn                                    |
| Dependencies     | `requirements.txt` + pip                    | `pyproject.toml` + uv                       |
| Categories       | cs.CV, cs.LG, cs.CL, cs.AI, cs.NE, cs.RO   | + stat.ML, cs.HC, cs.IR  (dropped cs.RO)   |

---

## Project structure

```
arxiv-sanity-lite-modern/
├── run.sh                  # fetch + compute + serve (all-in-one)
├── serve.py                # Flask application
├── arxiv_daemon.py         # Fetches papers from arxiv API
├── compute.py              # Trains TF-IDF vectorizer, saves features
├── send_emails.py          # Sends daily recommendation digests
├── thumb_daemon.py         # Downloads PDFs and generates thumbnails
├── paper_dl.py             # Downloads arxiv LaTeX source → Markdown via pandoc
├── main.py                 # Entrypoint stub
├── requirements.txt        # Pinned dependencies (pip fallback)
├── pyproject.toml          # Project metadata and dependencies (uv)
├── uv.lock                 # Locked dependency tree
├── aslite/
│   ├── db.py               # All database access (papers, metas, tags, features)
│   └── arxiv.py            # arxiv API client
├── templates/              # Jinja2 HTML templates
├── static/
│   ├── style.css           # CSS custom properties design system
│   ├── paper_list.js       # Vanilla ES6 — paper cards, tag interactions
│   └── thumb/              # Generated paper thumbnails (gitignored)
├── data/                   # SQLite databases and feature pickle (gitignored)
│   └── papers/<pid>/       # Downloaded Markdown conversions (gitignored)
│       ├── paper.md
│       └── figures/
└── CLAUDE.md
```

---

## License

MIT
