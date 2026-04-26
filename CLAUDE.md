# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

**Install dependencies (uv is preferred):**
```bash
uv sync
```

**Run everything (fetch papers, compute features if needed, start server):**
```bash
bash run.sh
# optional overrides:
PORT=8080 WORKERS=4 bash run.sh
```

During development (auto-reload on file changes):
```bash
uv run flask --app serve run --debug
```

**Generate a production secret key (run once, keeps sessions across restarts):**
```bash
python -c "import secrets; print(secrets.token_urlsafe(16))" > secret_key.txt
```
Without `secret_key.txt` the server falls back to `'devkey'` and prints a warning — fine for local use, not for production.

**Update paper database only (without starting the server):**
```bash
uv run arxiv_daemon.py --num 2000   # exits 0 if new papers, 1 if nothing changed
uv run compute.py                   # only needed after new papers are fetched
```

**Send recommendation emails** (requires `sendgrid` and a `sendgrid_api_key.txt` file):
```bash
uv run send_emails.py
```

**Generate paper thumbnails** (requires ImageMagick `convert` and `montage`):
```bash
uv run thumb_daemon.py
```

**Download a paper's LaTeX source and convert to Markdown** (requires `pandoc`):
```bash
uv run paper_dl.py 2301.00001            # download and convert
uv run paper_dl.py 2301.00001 --force    # re-download even if already done
uv run paper_dl.py --list                # show all converted papers
```
Output: `data/papers/<pid>/paper.md` with figures in `data/papers/<pid>/figures/`.
The web UI also exposes a "↓ md" button on each paper card (`GET /download/<pid>`).

## Architecture

### Data pipeline

1. **`arxiv_daemon.py`** — polls the arxiv API for new CS papers (cv, lg, cl, ai, ne, ro), stores raw paper data into SQLite via `aslite/db.py`. Exits 0 if anything was added, 1 if nothing changed.
2. **`compute.py`** — reads all paper abstracts from `papers.db` and trains a TF-IDF vectorizer (sklearn), saves the sparse feature matrix to `data/features.p`.
3. **`serve.py`** — Flask app. Loads features into memory at startup, ranks papers with `LogisticRegression` on request, caches results per user.

### Database layer (`aslite/db.py`)

All storage is in the `data/` directory:
- **`data/papers.db`** — `papers` table (CompressedSqliteDict, full paper JSON blobs)
- **`data/metas.db`** — proper SQLite table `metas(pid TEXT, time REAL)` — fast sorted queries without unpickling
- **`data/dict.db`** — `tags` table (user → `{tag: set(pids)}`), `last_active`, `email`
- **`data/features.p`** — pickle with keys: `pids`, `x` (sparse float32 tfidf matrix), `vocab`, `idf`

On first run after upgrade, `migrate_metas_from_sqlitedict()` auto-migrates old metas from SqliteDict format into `metas.db`.

### Flask server (`serve.py`)

- **Authentication**: username-only sessions (no passwords), signed cookie. `secret_key.txt` in project root; falls back to `'devkey'`.
- **Ranking modes**: `time`, `search`, `tags`, `pid` (nearest-neighbour), `random`.
- **In-memory caches**: features reloaded on `features.p` mtime change; rank results cached per `(user, tags_fingerprint, C)`; sorted metas cached on `metas.db` mtime change; inverted search index cached on `papers.db` mtime change; thumbnail set cached on `static/thumb/` mtime change. All caches invalidated automatically when source files change.
- **Classifier**: `LogisticRegression(solver='lbfgs')` — multithreaded BLAS, faster than LinearSVC on Apple Silicon.
- **`GET /download/<pid>`** — downloads arxiv LaTeX source, converts to Markdown via pandoc, saves to `data/papers/<pid>/paper.md`. Returns `{"status": "ok", "path": "..."}` or `{"status": "error", "msg": "..."}`.

### Paper download pipeline (`paper_dl.py`)

Standalone script (also imported by `serve.py`):

1. Fetches `https://arxiv.org/src/<pid>` — arxiv returns a `.tar.gz` of the LaTeX source
2. Unpacks the archive; handles tar.gz, plain tar, bare .tex, and gzip-only edge cases
3. Detects the root `.tex` file by scoring on `\documentclass` + `\begin{document}` presence and file size
4. Runs `pandoc <main.tex> --from latex --to markdown --extract-media=figures` — math preserved as `$...$`/`$$...$$`, figures extracted to `data/papers/<pid>/figures/` and referenced as relative paths in the Markdown

### Frontend

- Jinja2 templates in `templates/`, CSS in `static/style.css` (CSS custom properties, no framework).
- No React, no build step. `static/paper_list.js` is plain ES6 — renders paper cards, handles live tag add/remove via fetch without page reloads.
- Inspect page (`/inspect`) is server-rendered Jinja2 — no JS required.
