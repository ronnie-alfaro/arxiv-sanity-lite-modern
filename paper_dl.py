"""
Downloads the LaTeX source of an arxiv paper and converts it to Markdown via pandoc.

Usage:
    uv run paper_dl.py 2301.00001
    uv run paper_dl.py 2301.00001 --force      # re-download even if already done
    uv run paper_dl.py --list                  # show all downloaded papers

Output layout:
    data/papers/<pid>/paper.md
    data/papers/<pid>/figures/   (images extracted by pandoc, if any)

Requires pandoc: brew install pandoc
"""

import argparse
import gzip
import io
import logging
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from aslite.db import DATA_DIR, get_metas_db_conn

log = logging.getLogger(__name__)

PAPERS_DIR = DATA_DIR / 'papers'
ARXIV_SRC_URL  = 'https://arxiv.org/src/{pid}'
ARXIV_HTML_URL = 'https://arxiv.org/html/{pid}'

HTML_THRESHOLD_BYTES = 1_500_000  # default: use HTML path for sources larger than this


# ── Source unpacking ───────────────────────────────────────────────────────────

def _unpack(raw: bytes, dest: Path) -> None:
    """Unpack arxiv source bytes into dest directory."""
    is_gzip = raw[:2] == b'\x1f\x8b'

    if is_gzip:
        try:
            with tarfile.open(fileobj=io.BytesIO(raw), mode='r:gz') as tf:
                tf.extractall(dest)
            return
        except tarfile.TarError:
            # gzip but not a tar — single compressed .tex file
            (dest / 'main.tex').write_bytes(gzip.decompress(raw))
            return

    # plain tar (no gzip)
    try:
        with tarfile.open(fileobj=io.BytesIO(raw), mode='r:') as tf:
            tf.extractall(dest)
        return
    except tarfile.TarError:
        pass

    # bare .tex or unknown — write as-is and let pandoc try
    (dest / 'main.tex').write_bytes(raw)


# ── Main .tex detection ────────────────────────────────────────────────────────

def _find_main_tex(directory: Path) -> Path | None:
    """
    Return the most likely root .tex file in directory.

    Priority (descending):
      1. has \\begin{document}  AND  \\documentclass  → perfect root
      2. has \\begin{document}  only                  → split-preamble root
      3. has \\documentclass    only                  → preamble file (avoid)
      4. neither                                      → section fragment (avoid)
    Within each tier, largest file wins.
    """
    tex_files = [f for f in directory.rglob('*.tex')
                 if not f.name.startswith('.')]
    if not tex_files:
        return None

    def score(f: Path) -> tuple:
        try:
            text = f.read_text(errors='ignore')
        except OSError:
            return (0, 0, 0)
        has_begin    = int(r'\begin{document}' in text)
        has_docclass = int(r'\documentclass'   in text)
        return (has_begin, has_docclass, f.stat().st_size)

    return max(tex_files, key=score)


# ── HTML fallback ──────────────────────────────────────────────────────────────

def _convert_via_html(pid: str, out_md: Path, out_dir: Path, pandoc_timeout: int) -> None:
    """Fetch the arxiv HTML rendering of *pid* and convert to Markdown via pandoc."""
    url = ARXIV_HTML_URL.format(pid=pid)
    log.info('%s: fetching HTML version %s', pid, url)
    with httpx.Client(follow_redirects=True, timeout=120) as client:
        resp = client.get(url)

    if resp.status_code == 404:
        raise ValueError(f'{pid}: no HTML version available on arxiv (404)')
    resp.raise_for_status()

    figures_dir = out_dir / 'figures'
    cmd = [
        'pandoc', '-',
        '--from', 'html',
        '--to', 'markdown',
        '--extract-media', str(figures_dir),
        '--wrap=none',
        '--standalone',
        '-o', str(out_md),
    ]
    log.info('%s: running pandoc (HTML→MD, timeout=%ds)', pid, pandoc_timeout)
    try:
        result = subprocess.run(
            cmd,
            input=resp.text,
            capture_output=True,
            text=True,
            timeout=pandoc_timeout,
        )
    except subprocess.TimeoutExpired:
        (out_dir / 'failed').write_text(f'pandoc HTML timeout after {pandoc_timeout}s\n')
        raise RuntimeError(f'pandoc HTML conversion timed out after {pandoc_timeout}s')

    if result.stderr:
        log.debug('%s: pandoc stderr:\n%s', pid, result.stderr[:800])

    if result.returncode != 0 and not out_md.exists():
        raise RuntimeError(f'pandoc HTML conversion failed: {result.stderr[:300]}')


# ── Core conversion ────────────────────────────────────────────────────────────

def download_and_convert(
    pid: str,
    force: bool = False,
    pandoc_timeout: int = 150,
    html_threshold: int = HTML_THRESHOLD_BYTES,
) -> Path:
    """
    Download the arxiv LaTeX source for *pid* and convert to Markdown.

    If the compressed source exceeds *html_threshold* bytes, fetches the arxiv
    HTML rendering instead (faster pandoc, avoids macro-expansion hangs).

    Returns the path to the generated paper.md.
    Raises ValueError / RuntimeError on unrecoverable errors.
    On pandoc timeout, writes a 'failed' marker so future --all runs skip it.
    """
    if shutil.which('pandoc') is None:
        raise RuntimeError(
            'pandoc not found — install with: brew install pandoc'
        )

    out_dir = (PAPERS_DIR / pid).resolve()
    out_md  = out_dir / 'paper.md'

    if out_md.exists() and not force:
        log.info('%s: already converted at %s', pid, out_md)
        return out_md

    out_dir.mkdir(parents=True, exist_ok=True)

    # ── Fetch source ──────────────────────────────────────────────────────────
    url = ARXIV_SRC_URL.format(pid=pid)
    log.info('%s: fetching %s', pid, url)
    with httpx.Client(follow_redirects=True, timeout=120) as client:
        resp = client.get(url)
    resp.raise_for_status()

    ct = resp.headers.get('content-type', '')
    log.info('%s: content-type=%r  size=%d bytes', pid, ct, len(resp.content))

    if 'pdf' in ct.lower() and resp.content[:4] == b'%PDF':
        raise ValueError(
            f'{pid}: only a compiled PDF is available — no LaTeX source on arxiv'
        )

    # ── Large source → use HTML rendering instead ─────────────────────────────
    if len(resp.content) > html_threshold:
        log.info('%s: source %d bytes > threshold %d — using HTML path',
                 pid, len(resp.content), html_threshold)
        _convert_via_html(pid, out_md, out_dir, pandoc_timeout)
        log.info('%s: ✓ (via HTML)  %s', pid, out_md)
        return out_md

    # ── Unpack into temp dir ──────────────────────────────────────────────────
    with tempfile.TemporaryDirectory(prefix='arxiv_dl_') as tmp:
        work = Path(tmp)
        _unpack(resp.content, work)

        main_tex = _find_main_tex(work)
        if main_tex is None:
            raise FileNotFoundError(f'{pid}: no .tex files found in source archive')
        log.info('%s: main .tex → %s', pid, main_tex.relative_to(work))

        # ── Run pandoc ────────────────────────────────────────────────────────
        figures_dir = out_dir / 'figures'
        cmd = [
            'pandoc', main_tex.name,
            '--from', 'latex',
            '--to', 'markdown',
            '--extract-media', str(figures_dir),
            '--wrap=none',
            '--standalone',
            '-o', str(out_md),
        ]
        log.info('%s: running pandoc (timeout=%ds)', pid, pandoc_timeout)
        try:
            result = subprocess.run(
                cmd,
                cwd=str(main_tex.parent),
                capture_output=True,
                text=True,
                timeout=pandoc_timeout,
            )
        except subprocess.TimeoutExpired:
            (out_dir / 'failed').write_text(
                f'pandoc timeout after {pandoc_timeout}s\n'
            )
            raise RuntimeError(
                f'pandoc timed out after {pandoc_timeout}s — marked as failed'
            )

        if result.stderr:
            # pandoc writes warnings to stderr even on success
            log.debug('%s: pandoc stderr:\n%s', pid, result.stderr[:800])

        if result.returncode != 0 and not out_md.exists():
            raise RuntimeError(
                f'pandoc exited {result.returncode}: {result.stderr[:300]}'
            )

    log.info('%s: ✓  %s', pid, out_md)
    return out_md


# ── CLI ────────────────────────────────────────────────────────────────────────

def _parse_date_range(spec: str) -> datetime:
    """
    Parse a date-range spec like '1w', '2m', '3w' into a cutoff datetime (UTC).
    Raises argparse.ArgumentTypeError on bad input.
    """
    m = re.fullmatch(r'(\d+)([wm])', spec.strip().lower())
    if not m:
        raise argparse.ArgumentTypeError(
            f"invalid date range {spec!r} — use e.g. '1w' (weeks) or '2m' (months)"
        )
    n, unit = int(m.group(1)), m.group(2)
    delta = timedelta(weeks=n) if unit == 'w' else timedelta(days=n * 30)
    return datetime.now(tz=timezone.utc) - delta


def _cmd_all(since: datetime, force: bool, sleep: float, pandoc_timeout: int, html_threshold: int, limit: int) -> None:
    """Download and convert all papers in the DB published since *since*."""
    cutoff = since.timestamp()
    with get_metas_db_conn() as conn:
        rows = conn.execute(
            'SELECT pid FROM metas WHERE time >= ? ORDER BY time DESC',
            (cutoff,),
        ).fetchall()

    pids = [r[0] for r in rows]
    if not pids:
        print('No papers found in that date range.')
        return
    if limit:
        pids = pids[:limit]

    already      = sum(1 for p in pids if (PAPERS_DIR / p / 'paper.md').exists())
    prev_failed  = sum(1 for p in pids if not (PAPERS_DIR / p / 'paper.md').exists()
                                       and (PAPERS_DIR / p / 'failed').exists())
    todo = [p for p in pids if force or (
        not (PAPERS_DIR / p / 'paper.md').exists()
        and not (PAPERS_DIR / p / 'failed').exists()
    )]
    print(f'Found {len(pids)} papers since {since.date()} — '
          f'{already} done, {prev_failed} previously failed (skipped), '
          f'{len(todo)} to download.')

    ok = failed = skipped = 0
    for i, pid in enumerate(todo, 1):
        print(f'[{i}/{len(todo)}] {pid}', end=' ', flush=True)
        try:
            download_and_convert(pid, force=force, pandoc_timeout=pandoc_timeout,
                                 html_threshold=html_threshold)
            print('✓')
            ok += 1
        except KeyboardInterrupt:
            print('⏭  skipped  (Ctrl+C again during sleep to quit)')
            skipped += 1
        except Exception as exc:
            print(f'✗  {exc}')
            failed += 1
        if i < len(todo):
            try:
                time.sleep(sleep)
            except KeyboardInterrupt:
                print('\nAborted.')
                break

    print(f'\nDone — {ok} converted, {failed} failed, {skipped} skipped.')


def _cmd_list() -> None:
    if not PAPERS_DIR.exists():
        print('No papers downloaded yet.')
        return
    papers = sorted(
        p for p in PAPERS_DIR.iterdir()
        if (p / 'paper.md').exists()
    )
    if not papers:
        print('No papers downloaded yet.')
        return
    for p in papers:
        md   = p / 'paper.md'
        figs = list((p / 'figures').glob('*')) if (p / 'figures').exists() else []
        size = md.stat().st_size
        print(f'{p.name:<20}  {size/1024:>7.1f} KB  {len(figs)} figure(s)')


if __name__ == '__main__':
    logging.basicConfig(
        level=logging.INFO,
        format='%(levelname)s  %(message)s',
        datefmt='%H:%M:%S',
    )

    parser = argparse.ArgumentParser(
        description='Download arxiv LaTeX source and convert to Markdown'
    )
    parser.add_argument('pid', nargs='?', help='arxiv paper ID, e.g. 2301.00001')
    parser.add_argument('--force', action='store_true',
                        help='Re-download and re-convert even if paper.md exists')
    parser.add_argument('--list', action='store_true',
                        help='List all already-converted papers')
    parser.add_argument('--all', action='store_true',
                        help='Download all not-yet-converted papers in the date range')
    parser.add_argument('--date-range', default='1w', metavar='RANGE',
                        help="How far back to look with --all (e.g. '1w', '2m'). Default: 1w")
    parser.add_argument('--sleep', type=float, default=2.0, metavar='SECS',
                        help='Seconds to wait between downloads with --all (default: 2)')
    parser.add_argument('--pandoc-timeout', type=int, default=150, metavar='SECS',
                        help='Kill pandoc if it runs longer than this many seconds (default: 150)')
    parser.add_argument('--html-threshold', type=int, default=HTML_THRESHOLD_BYTES, metavar='BYTES',
                        help='Use HTML→MD for sources larger than this (default: 1500000)')
    parser.add_argument('--limit', type=int, default=50, metavar='N',
                        help='Max papers to download with --all, newest first (default: 50). 0 = no limit')
    parser.add_argument('--out-dir', default=None,
                        help='Override base output directory (default: data/papers/)')
    args = parser.parse_args()

    if args.out_dir:
        import paper_dl as _self
        _self.PAPERS_DIR = Path(args.out_dir)

    if args.list:
        _cmd_list()
        sys.exit(0)

    if args.all:
        try:
            since = _parse_date_range(args.date_range)
        except argparse.ArgumentTypeError as exc:
            parser.error(str(exc))
        _cmd_all(since, force=args.force, sleep=args.sleep,
                 pandoc_timeout=args.pandoc_timeout, html_threshold=args.html_threshold,
                 limit=args.limit)
        sys.exit(0)

    if not args.pid:
        parser.error('pid is required unless --list or --all is used')

    try:
        out = download_and_convert(args.pid, force=args.force, pandoc_timeout=args.pandoc_timeout,
                                   html_threshold=args.html_threshold)
        print(f'Saved → {out}')
    except Exception as exc:
        log.error('%s', exc)
        sys.exit(1)
