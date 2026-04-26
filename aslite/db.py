"""
Database support functions.
The idea is that none of the individual scripts deal directly with the file system.
Any of the file system I/O and the associated settings are in this single file.
"""

import os
import pickle
import sqlite3
import tempfile
import zlib
from contextlib import contextmanager
from pathlib import Path

from sqlitedict import SqliteDict

# -----------------------------------------------------------------------------
# global configuration

DATA_DIR = Path('data')

# -----------------------------------------------------------------------------
# utilities for safe writing of a pickle file

@contextmanager
def open_atomic(filepath: Path, *args, **kwargs):
    """
    Open temporary file object that atomically moves to destination upon exiting.
    Allows reading and writing to and from the same filename.
    """
    fsync = kwargs.pop('fsync', False)
    fd, tmppath = tempfile.mkstemp(dir=filepath.parent)
    os.close(fd)
    try:
        with open(tmppath, *args, **kwargs) as f:
            yield f
            if fsync:
                f.flush()
                os.fsync(f.fileno())
        os.rename(tmppath, filepath)
    except Exception:
        try:
            os.remove(tmppath)
        except OSError:
            pass
        raise


def safe_pickle_dump(obj, fname: Path):
    """
    Prevents a case where one process could be writing a pickle file
    while another process is reading it, causing a crash. The solution
    is to write the pickle file to a temporary file and then move it.
    """
    with open_atomic(fname, 'wb') as f:
        pickle.dump(obj, f, protocol=pickle.HIGHEST_PROTOCOL)

# -----------------------------------------------------------------------------

class CompressedSqliteDict(SqliteDict):
    """ overrides the encode/decode methods to use zlib, so we get compressed storage """

    def __init__(self, *args, **kwargs):

        def encode(obj):
            return sqlite3.Binary(zlib.compress(pickle.dumps(obj, pickle.HIGHEST_PROTOCOL)))

        def decode(obj):
            return pickle.loads(zlib.decompress(bytes(obj)))

        super().__init__(*args, **kwargs, encode=encode, decode=decode)

# -----------------------------------------------------------------------------
# Papers and tags — still stored as SqliteDict (compressed blobs)
#
# flag='c': open for read/write, creating the db/table if necessary
# flag='r': open for read-only

PAPERS_DB_FILE = DATA_DIR / 'papers.db'
DICT_DB_FILE   = DATA_DIR / 'dict.db'


def get_papers_db(flag='r', autocommit=True):
    assert flag in ['r', 'c']
    return CompressedSqliteDict(str(PAPERS_DB_FILE), tablename='papers', flag=flag, autocommit=autocommit)


def get_tags_db(flag='r', autocommit=True):
    assert flag in ['r', 'c']
    return CompressedSqliteDict(str(DICT_DB_FILE), tablename='tags', flag=flag, autocommit=autocommit)


def get_last_active_db(flag='r', autocommit=True):
    assert flag in ['r', 'c']
    return SqliteDict(str(DICT_DB_FILE), tablename='last_active', flag=flag, autocommit=autocommit)


def get_email_db(flag='r', autocommit=True):
    assert flag in ['r', 'c']
    return SqliteDict(str(DICT_DB_FILE), tablename='email', flag=flag, autocommit=autocommit)

# -----------------------------------------------------------------------------
# Metas — proper SQLite table instead of SqliteDict
#
# Old schema (SqliteDict): metas(key TEXT, value BLOB) — stored pickled {_time: float}
# New schema: metas(pid TEXT PRIMARY KEY, time REAL)
#
# Queries like "all pids sorted by time" are 10-100× faster because SQLite
# sorts natively in C instead of loading and unpickling every row in Python.

METAS_DB_FILE = DATA_DIR / 'metas.db'


def _ensure_metas_table(conn: sqlite3.Connection):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS metas (
            pid  TEXT PRIMARY KEY,
            time REAL NOT NULL
        )
    """)
    conn.commit()


@contextmanager
def get_metas_db_conn():
    """Context manager yielding an open sqlite3 connection to the metas table."""
    conn = sqlite3.connect(str(METAS_DB_FILE))
    _ensure_metas_table(conn)
    try:
        yield conn
    finally:
        conn.close()


def store_meta(conn: sqlite3.Connection, pid: str, time_val: float):
    """Insert or replace a single metas row. Caller is responsible for commit."""
    conn.execute("INSERT OR REPLACE INTO metas VALUES (?, ?)", (pid, time_val))


def migrate_metas_from_sqlitedict():
    """
    One-time migration: reads the old SqliteDict metas table from papers.db
    and writes it into the new metas.db.

    Safe to call on every startup — exits immediately if metas.db already exists
    or if there is nothing to migrate.
    """
    if METAS_DB_FILE.exists():
        return  # already done
    if not PAPERS_DB_FILE.exists():
        return  # fresh install, nothing to migrate

    try:
        old = SqliteDict(str(PAPERS_DB_FILE), tablename='metas', flag='r')
        rows = [(pid, meta['_time']) for pid, meta in old.items()]
        old.close()
    except Exception:
        rows = []

    if not rows:
        return

    with get_metas_db_conn() as conn:
        conn.executemany("INSERT OR REPLACE INTO metas VALUES (?, ?)", rows)
        conn.commit()

    print(f"[db] migrated {len(rows)} metas entries → {METAS_DB_FILE}")

# -----------------------------------------------------------------------------
# Feature store — pickle file with tfidf matrix and vocabulary

FEATURES_FILE = DATA_DIR / 'features.p'


def save_features(features: dict):
    """ takes the features dict and saves it to disk """
    safe_pickle_dump(features, FEATURES_FILE)


def load_features() -> dict:
    """ loads the features dict from disk """
    with open(FEATURES_FILE, 'rb') as f:
        return pickle.load(f)
