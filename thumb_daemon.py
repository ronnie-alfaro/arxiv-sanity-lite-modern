"""
Iterates over the current database and makes best effort to download the papers,
convert them to thumbnail images and save them to disk, for display in the UI.
Atm only runs the most recent 5K papers. Intended to be run as a cron job daily
or something like that.
"""

import subprocess
import time
import random
from pathlib import Path

import httpx

from aslite.db import get_papers_db, get_metas_db_conn, migrate_metas_from_sqlitedict

# create the tmp directory if it does not exist, where we will do temporary work
TMP_DIR = Path('tmp')
TMP_DIR.mkdir(exist_ok=True)
# create the thumb directory, where we will store the paper thumbnails
THUMB_DIR = Path('static') / 'thumb'
THUMB_DIR.mkdir(parents=True, exist_ok=True)

# migrate metas on first run after upgrade
migrate_metas_from_sqlitedict()

# open the database, determine which papers we'll try to get thumbs for
pdb = get_papers_db()
with get_metas_db_conn() as mconn:
    keys = [row[0] for row in mconn.execute(
        "SELECT pid FROM metas ORDER BY time DESC LIMIT 5000"
    ).fetchall()]

for i, key in enumerate(keys):
    time.sleep(0.01)  # for safety

    # the path where we would store the thumbnail for this key
    thumb_path = THUMB_DIR / f'{key}.jpg'
    if thumb_path.exists():
        continue

    # fetch the paper
    p = pdb[key]
    print(f"{i}/{len(keys)}: paper to process: {key}")

    # get the link to the pdf
    url = p['link'].replace('abs', 'pdf')

    # attempt to download the pdf
    print(f"attempting to download pdf from: {url}")
    try:
        response = httpx.get(url, timeout=10, follow_redirects=True)
        response.raise_for_status()
        (TMP_DIR / 'paper.pdf').write_bytes(response.content)
        print("OK")
    except Exception as e:
        print(f"error downloading the pdf at url {url}")
        print(e)
        continue
    time.sleep(5 + random.uniform(0, 5))  # take a breather

    # mv away the previous temporary files if they exist
    for j in range(8):
        f1 = TMP_DIR / f'thumb-{j}.png'
        f2 = TMP_DIR / f'thumbbuf-{j}.png'
        if f1.exists():
            f1.rename(f2)

    # convert pdf to png images per page. use a timeout because convert can enter an infinite loop.
    # this command will generate up to 8 independent images thumb-0.png ... thumb-7.png
    print("converting the pdf to png images")
    try:
        subprocess.run(
            ['convert', 'tmp/paper.pdf[0-7]', '-thumbnail', 'x156', str(TMP_DIR / 'thumb.png')],
            timeout=20,
            check=False,
        )
    except subprocess.TimeoutExpired:
        print("convert command did not terminate in 20 seconds, skipping.")
        continue

    if not (TMP_DIR / 'thumb-0.png').exists():
        print("could not render pdf, skipping")
        continue

    # concatenate the available page images into one strip
    thumb_files = sorted(TMP_DIR.glob('thumb-[0-9].png'))
    cmd = ['montage', '-mode', 'concatenate', '-quality', '80', '-tile', 'x1',
           *[str(f) for f in thumb_files], str(thumb_path)]
    print(' '.join(cmd))
    subprocess.run(cmd, check=False)

    # remove the temporary paper.pdf file
    tmp_pdf = TMP_DIR / 'paper.pdf'
    if tmp_pdf.exists():
        tmp_pdf.unlink()
