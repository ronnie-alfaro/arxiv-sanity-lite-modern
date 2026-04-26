"""
Flask server backend

ideas:
- allow delete of tags
- unify all different pages into single search filter sort interface
- special single-image search just for paper similarity
"""

import os
import re
import time
from pathlib import Path
from random import shuffle

import numpy as np
from sklearn.linear_model import LogisticRegression

from flask import Flask, request, redirect, url_for
from flask import render_template
from flask import g  # global session-level object
from flask import session

from aslite.db import (
    get_papers_db, get_metas_db_conn, get_tags_db, get_last_active_db, get_email_db,
    load_features, FEATURES_FILE, PAPERS_DB_FILE, METAS_DB_FILE,
    migrate_metas_from_sqlitedict,
)

# run migration once at import time (no-op if already done)
migrate_metas_from_sqlitedict()

# -----------------------------------------------------------------------------
# inits and globals

RET_NUM = 25  # number of papers to return per page

app = Flask(__name__)

# set the secret key so we can cryptographically sign cookies and maintain sessions
if os.path.isfile('secret_key.txt'):
    # example of generating a good key on your system is:
    # import secrets; secrets.token_urlsafe(16)
    with open('secret_key.txt') as f:
        sk = f.read().strip()
else:
    print("WARNING: no secret key found, using default devkey")
    sk = 'devkey'
app.secret_key = sk

# -----------------------------------------------------------------------------
# in-memory caches
#
# Features: loaded once from disk, reloaded automatically when features.p changes.
# _pid_to_idx and _itop are rebuilt at the same time.
#
# Rank results: keyed by (user, tags_fingerprint, C). Cleared when the user
# modifies their tags or when features are reloaded.
#
# Sorted metas: reloaded when metas.db mtime changes (after arxiv_daemon runs).
# Each entry is (pid, time_float) — plain values, no unpickling.
#
# Search index: inverted index word -> {pid: score}, rebuilt when papers.db
# mtime changes. First build reads all papers and may take a few seconds.
#
# Thumbnail set: reloaded when static/thumb/ mtime changes.

_features: dict | None = None
_features_mtime: float = 0.0
_pid_to_idx: dict[str, int] = {}   # pid -> row index in feature matrix
_itop: dict[int, str] = {}         # row index -> pid

_rank_cache: dict = {}             # (user_or_key, tags_fp, C) -> (pids, scores, words)

_sorted_metas: list | None = None  # [(pid, time_float), ...] newest-first
_sorted_metas_mtime: float = 0.0

_search_index: dict[str, dict[str, float]] = {}  # word -> {pid: score}
_search_index_mtime: float = 0.0

_thumb_set: set[str] = set()       # pids that have a thumbnail on disk
_thumb_mtime: float = 0.0


def _get_features() -> dict | None:
    global _features, _features_mtime, _pid_to_idx, _itop, _rank_cache
    try:
        mtime = FEATURES_FILE.stat().st_mtime
    except OSError:
        return None
    if _features is None or mtime > _features_mtime:
        _features = load_features()
        _features_mtime = mtime
        _pid_to_idx = {p: i for i, p in enumerate(_features['pids'])}
        _itop = {i: p for i, p in enumerate(_features['pids'])}
        _rank_cache.clear()  # stale when features regenerate
    return _features


def _get_sorted_metas() -> list[tuple[str, float]]:
    """Returns [(pid, time_float), ...] sorted newest-first, from proper SQLite metas table."""
    global _sorted_metas, _sorted_metas_mtime
    try:
        mtime = METAS_DB_FILE.stat().st_mtime
    except OSError:
        mtime = 0.0
    if _sorted_metas is None or mtime > _sorted_metas_mtime:
        with get_metas_db_conn() as conn:
            _sorted_metas = conn.execute(
                "SELECT pid, time FROM metas ORDER BY time DESC"
            ).fetchall()
        _sorted_metas_mtime = mtime
    return _sorted_metas


def _tokenize(s: str) -> list[str]:
    """Lowercase alphanumeric word tokenization — used for both index building and queries."""
    return re.findall(r'[a-zA-Z0-9]+', s.lower())


def _get_search_index() -> dict[str, dict[str, float]]:
    """
    Inverted index: word -> {pid: score}.

    Score per word per paper:
      +10  if the word appears in the author string
      +20  if the word appears in the title
      +1–3 for each occurrence in the abstract (capped at 3)

    Rebuilt automatically when papers.db changes (i.e. after arxiv_daemon runs).
    First build reads all papers — may take a few seconds on a large DB.
    """
    global _search_index, _search_index_mtime
    try:
        mtime = PAPERS_DB_FILE.stat().st_mtime
    except OSError:
        return {}
    if not _search_index or mtime > _search_index_mtime:
        index: dict[str, dict[str, float]] = {}
        with get_papers_db() as pdb:
            for pid, p in pdb.items():
                author_words = set(_tokenize(' '.join(a['name'] for a in p['authors'])))
                title_words  = set(_tokenize(p['title']))
                abstract_tok = _tokenize(p['summary'])

                abstract_counts: dict[str, int] = {}
                for w in abstract_tok:
                    abstract_counts[w] = abstract_counts.get(w, 0) + 1

                for word in author_words | title_words | set(abstract_counts):
                    score = 0.0
                    if word in author_words:
                        score += 10.0
                    if word in title_words:
                        score += 20.0
                    score += min(3.0, abstract_counts.get(word, 0))
                    index.setdefault(word, {})[pid] = score

        _search_index = index
        _search_index_mtime = mtime
    return _search_index


def _get_thumb_set() -> set[str]:
    global _thumb_set, _thumb_mtime
    thumb_dir = Path('static/thumb')
    try:
        mtime = thumb_dir.stat().st_mtime
    except OSError:
        return set()
    if not _thumb_set or mtime > _thumb_mtime:
        _thumb_set = {f.stem for f in thumb_dir.glob('*.jpg')}
        _thumb_mtime = mtime
    return _thumb_set


def _invalidate_user_rank_cache(user: str):
    for key in [k for k in _rank_cache if k[0] == user]:
        del _rank_cache[key]

# -----------------------------------------------------------------------------
# globals that manage the (lazy) loading of per-request DB state

def get_tags():
    if g.user is None:
        return {}
    if not hasattr(g, '_tags'):
        with get_tags_db(flag='c') as tags_db:
            tags_dict = tags_db[g.user] if g.user in tags_db else {}
        g._tags = tags_dict
    return g._tags

def get_papers():
    if not hasattr(g, '_pdb'):
        g._pdb = get_papers_db(flag='c')
    return g._pdb

@app.before_request
def before_request():
    g.user = session.get('user', None)

    # record activity on this user so we can reserve periodic
    # recommendations heavy compute only for active users
    if g.user:
        with get_last_active_db(flag='c') as last_active_db:
            last_active_db[g.user] = int(time.time())

@app.teardown_request
def close_connection(error=None):
    if hasattr(g, '_pdb'):
        g._pdb.close()

# -----------------------------------------------------------------------------
# ranking utilities

def render_pid(pid):
    pdb = get_papers()
    tags = get_tags()
    thumbs = _get_thumb_set()
    d = pdb[pid]
    return dict(
        weight=0.0,
        id=d['_id'],
        title=d['title'],
        time=d['_time_str'],
        authors=', '.join(a['name'] for a in d['authors']),
        tags=', '.join(t['term'] for t in d['tags']),
        utags=[t for t, pids in tags.items() if pid in pids],
        summary=d['summary'],
        thumb_url=f'static/thumb/{pid}.jpg' if pid in thumbs else '',
    )

def random_rank():
    ms = _get_sorted_metas()
    pids = [k for k, t in ms]
    shuffle(pids)
    return pids, [0] * len(pids)

def time_rank():
    ms = _get_sorted_metas()
    tnow = time.time()
    return [k for k, t in ms], [(tnow - t) / 86400 for k, t in ms]  # age in days

def svm_rank(tags: str = '', pid: str = '', C: float = 0.01):
    # tags: one tag, comma-separated tags, or 'all'
    # pid: a specific paper id for nearest-neighbour search
    if not (tags or pid):
        return [], [], []

    features = _get_features()
    if features is None:
        return [], [], []

    x = features['x']
    n = x.shape[0]

    # build positive label vector and a stable cache key
    y = np.zeros(n, dtype=np.float32)
    if pid:
        if pid not in _pid_to_idx:
            return [], [], []
        y[_pid_to_idx[pid]] = 1.0
        cache_key = (None, f'pid:{pid}', C)
    else:
        tags_db = get_tags()
        tags_filter_to = set(tags_db.keys()) if tags == 'all' else set(tags.split(','))
        for tag, pids in tags_db.items():
            if tag in tags_filter_to:
                for p in pids:
                    if p in _pid_to_idx:
                        y[_pid_to_idx[p]] = 1.0
        active = {t: tags_db[t] for t in tags_filter_to if t in tags_db}
        fp = str(sorted((t, tuple(sorted(ps))) for t, ps in active.items()))
        cache_key = (g.user, fp, C)

    if cache_key in _rank_cache:
        return _rank_cache[cache_key]

    if y.sum() == 0:
        return [], [], []

    # LogisticRegression: same decision_function as LinearSVC, lbfgs uses
    # multithreaded BLAS which benefits from Apple Accelerate on M-series chips.
    clf = LogisticRegression(C=C, max_iter=1000, solver='lbfgs', n_jobs=-1)
    try:
        clf.fit(x, y)
    except ValueError:
        return [], [], []

    s = clf.decision_function(x)
    sortix = np.argsort(-s)
    result_pids = [_itop[ix] for ix in sortix]
    scores = [100 * float(s[ix]) for ix in sortix]

    ivocab = {v: k for k, v in features['vocab'].items()}
    weights = clf.coef_[0]
    sortix_w = np.argsort(-weights)
    words = [{'word': ivocab[ix], 'weight': float(weights[ix])}
             for ix in list(sortix_w[:40]) + list(sortix_w[-20:])]

    result = (result_pids, scores, words)
    _rank_cache[cache_key] = result
    return result

def search_rank(q: str = ''):
    """
    Inverted-index search. O(k × avg_results_per_term) instead of O(n × k × text_len).
    Index is built lazily on first search and cached until papers.db changes.
    """
    if not q:
        return [], []

    index = _get_search_index()
    scores: dict[str, float] = {}
    for qp in _tokenize(q):
        for pid, score in index.get(qp, {}).items():
            scores[pid] = scores.get(pid, 0) + score

    pairs = sorted(scores.items(), key=lambda x: x[1], reverse=True)
    return [p[0] for p in pairs], [p[1] for p in pairs]

# -----------------------------------------------------------------------------
# primary application endpoints

def default_context():
    return {'user': g.user if g.user is not None else ''}

@app.route('/', methods=['GET'])
def main():

    # defaults
    opt_rank = request.args.get('rank', 'time')
    opt_q = request.args.get('q', '')
    opt_tags = request.args.get('tags', '')
    opt_pid = request.args.get('pid', '')
    opt_time_filter = request.args.get('time_filter', '')
    opt_skip_have = request.args.get('skip_have', 'no')
    opt_svm_c = request.args.get('svm_c', '')
    opt_page_number = request.args.get('page_number', '1')

    if opt_q:
        opt_rank = 'search'

    try:
        C = float(opt_svm_c)
    except ValueError:
        C = 0.01

    words = []
    if opt_rank == 'search':
        pids, scores = search_rank(q=opt_q)
    elif opt_rank == 'tags':
        pids, scores, words = svm_rank(tags=opt_tags, C=C)
    elif opt_rank == 'pid':
        pids, scores, words = svm_rank(pid=opt_pid, C=C)
    elif opt_rank == 'time':
        pids, scores = time_rank()
    elif opt_rank == 'random':
        pids, scores = random_rank()
    else:
        raise ValueError(f"opt_rank {opt_rank!r} is not a thing")

    # filter by time using the cached metas dict for O(1) lookups
    if opt_time_filter:
        metas_dict = {k: t for k, t in _get_sorted_metas()}
        tnow = time.time()
        deltat = int(opt_time_filter) * 86400
        keep = [i for i, pid in enumerate(pids) if (tnow - metas_dict[pid]) < deltat]
        pids, scores = [pids[i] for i in keep], [scores[i] for i in keep]

    # optionally hide papers already tagged
    if opt_skip_have == 'yes':
        tags = get_tags()
        have = set().union(*tags.values())
        keep = [i for i, pid in enumerate(pids) if pid not in have]
        pids, scores = [pids[i] for i in keep], [scores[i] for i in keep]

    # paginate
    try:
        page_number = max(1, int(opt_page_number))
    except ValueError:
        page_number = 1
    start_index = (page_number - 1) * RET_NUM
    end_index = min(start_index + RET_NUM, len(pids))
    pids = pids[start_index:end_index]
    scores = scores[start_index:end_index]

    papers = [render_pid(pid) for pid in pids]
    for i, p in enumerate(papers):
        p['weight'] = float(scores[i])

    # n is the count of papers per tag, not the current page count
    tags = get_tags()
    rtags = [{'name': t, 'n': len(tag_pids)} for t, tag_pids in tags.items()]
    if rtags:
        rtags.append({'name': 'all'})

    context = default_context()
    context['papers'] = papers
    context['tags'] = rtags
    context['words'] = words
    context['words_desc'] = "Here are the top 40 most positive and bottom 20 most negative weights of the classifier. If they don't look great then try tuning the regularization strength hyperparameter svm_c above. Lower C is higher regularization."
    context['gvars'] = {
        'rank': opt_rank,
        'tags': opt_tags,
        'pid': opt_pid,
        'time_filter': opt_time_filter,
        'skip_have': opt_skip_have,
        'search_query': opt_q,
        'svm_c': str(C),
        'page_number': str(page_number),
    }
    return render_template('index.html', **context)

@app.route('/inspect', methods=['GET'])
def inspect():
    pid = request.args.get('pid', '')
    pdb = get_papers()
    if pid not in pdb:
        return "error, malformed pid"

    features = _get_features()
    if features is None:
        return "error, features not available"

    x = features['x']
    idf = features['idf']
    ivocab = {v: k for k, v in features['vocab'].items()}
    pix = _pid_to_idx.get(pid)
    if pix is None:
        return "error, pid not in feature index"

    wixs = np.flatnonzero(x[pix].toarray())
    words = [{'word': ivocab[ix], 'weight': float(x[pix, ix]), 'idf': float(idf[ix])}
             for ix in wixs]
    words.sort(key=lambda w: w['weight'], reverse=True)

    context = default_context()
    context['paper'] = render_pid(pid)
    context['words'] = words
    context['words_desc'] = "The following are the tokens and their (tfidf) weight in the paper vector. This is the actual summary that feeds into the classifier to power recommendations, so hopefully it is good and representative!"
    return render_template('inspect.html', **context)

@app.route('/profile')
def profile():
    context = default_context()
    with get_email_db(flag='c') as edb:
        email = edb.get(g.user, '')
        context['email'] = email
    return render_template('profile.html', **context)

@app.route('/stats')
def stats():
    ms = _get_sorted_metas()
    times = [t for k, t in ms]
    tstr = lambda t: time.strftime('%b %d %Y', time.localtime(t))

    context = default_context()
    context['num_papers'] = len(ms)
    if ms:
        context['earliest_paper'] = tstr(min(times))
        context['latest_paper'] = tstr(max(times))
    else:
        context['earliest_paper'] = 'N/A'
        context['latest_paper'] = 'N/A'

    tnow = time.time()
    for thr in [1, 6, 12, 24, 48, 72, 96]:
        context[f'thr_{thr}'] = len([t for t in times if t > tnow - thr * 3600])

    return render_template('stats.html', **context)

@app.route('/about')
def about():
    return render_template('about.html', **default_context())

# -----------------------------------------------------------------------------
# tag endpoints — all mutating operations also invalidate the rank cache

@app.route('/add/<pid>/<tag>')
def add(pid=None, tag=None):
    if g.user is None:
        return "error, not logged in"
    if tag in ('all', 'null'):
        return f"error, cannot add the protected tag {tag!r}"

    with get_tags_db(flag='c') as tags_db:
        d = tags_db.get(g.user, {})
        if tag not in d:
            d[tag] = set()
        d[tag].add(pid)
        tags_db[g.user] = d

    _invalidate_user_rank_cache(g.user)
    print(f"added paper {pid} to tag {tag} for user {g.user}")
    return "ok: " + str(d)

@app.route('/sub/<pid>/<tag>')
def sub(pid=None, tag=None):
    if g.user is None:
        return "error, not logged in"

    with get_tags_db(flag='c') as tags_db:
        if g.user not in tags_db:
            return "user has no library of tags ¯\_(ツ)_/¯"
        d = tags_db[g.user]
        if tag not in d:
            return f"user doesn't have the tag {tag}"
        if pid not in d[tag]:
            return f"user doesn't have paper {pid} in tag {tag}"
        d[tag].remove(pid)
        if len(d[tag]) == 0:
            del d[tag]
        tags_db[g.user] = d

    _invalidate_user_rank_cache(g.user)
    return f"ok removed pid {pid} from tag {tag}"

@app.route('/del/<tag>')
def delete_tag(tag=None):
    if g.user is None:
        return "error, not logged in"

    with get_tags_db(flag='c') as tags_db:
        if g.user not in tags_db:
            return "user does not have a library"
        d = tags_db[g.user]
        if tag not in d:
            return "user does not have this tag"
        del d[tag]
        tags_db[g.user] = d

    _invalidate_user_rank_cache(g.user)
    print(f"deleted tag {tag} for user {g.user}")
    return "ok: " + str(d)

# -----------------------------------------------------------------------------
# auth endpoints

@app.route('/login', methods=['POST'])
def login():
    if g.user is None:
        username = request.form.get('username', '').strip()
        if username:
            session['user'] = username
    return redirect(url_for('profile'))

@app.route('/logout')
def logout():
    session.pop('user', None)
    return redirect(url_for('profile'))

# -----------------------------------------------------------------------------
# paper download (LaTeX source → Markdown via pandoc)

@app.route('/download/<pid>')
def download_paper(pid):
    if not re.match(r'^\d{4}\.\d{4,5}(v\d+)?$', pid):
        return {'status': 'error', 'msg': 'invalid pid'}, 400
    try:
        from paper_dl import download_and_convert
        path = download_and_convert(pid)
        return {'status': 'ok', 'path': str(path)}
    except Exception as exc:
        return {'status': 'error', 'msg': str(exc)}, 500

# -----------------------------------------------------------------------------
# user settings

@app.route('/register_email', methods=['POST'])
def register_email():
    email = request.form['email']
    if g.user:
        proper_email = re.match(r'^[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,4}$', email, re.IGNORECASE)
        if email == '' or proper_email:
            with get_email_db(flag='c') as edb:
                edb[g.user] = email
    return redirect(url_for('profile'))
