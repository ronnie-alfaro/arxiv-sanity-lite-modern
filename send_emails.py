"""
Compose and send recommendation emails to arxiv-sanity-lite users!

I run this script in a cron job to send out emails to the users with their
recommendations. There's a bit of copy paste code here but I expect that
the recommendations may become more complex in the future, so this is ok for now.

You'll notice that the file sendgrid_api_key.txt is not in the repo, you'd have
to manually register with sendgrid yourself, get an API key and put it in the file.
"""

import os
import time
import argparse

import numpy as np
from sklearn.linear_model import LogisticRegression

import sendgrid
from sendgrid.helpers.mail import Mail

from aslite.db import load_features
from aslite.db import get_tags_db
from aslite.db import get_metas_db_conn, migrate_metas_from_sqlitedict
from aslite.db import get_papers_db
from aslite.db import get_email_db

# -----------------------------------------------------------------------------
# the html template for the email

template = """
<!DOCTYPE HTML>
<html>

<head>
<style>
body {
    font-family: Arial, sans-serif;
}
.s {
    font-weight: bold;
    margin-right: 10px;
}
.a {
    color: #333;
}
.u {
    font-size: 12px;
    color: #333;
    margin-bottom: 10px;
}
.f {
    color: #933;
    display: inline-block;
}
</style>
</head>

<body>

<br><br>
<div>Hi! Here are your <a href="https://arxiv-sanity-lite.com">arxiv-sanity-lite</a> recommendations. __STATS__</div>
<br><br>

<div>
    __CONTENT__
</div>

<br><br>
<div>
To stop these emails remove your email in your <a href="https://arxiv-sanity-lite.com/profile">account</a> settings. (your account is __ACCOUNT__).
</div>
<div> <3, arxiv-sanity-lite. </div>

</body>
</html>
"""

# -----------------------------------------------------------------------------

def calculate_recommendation(tags, time_delta=3):
    # how recent papers are we recommending? in days

    # a bit of preprocessing
    x, pids = features['x'], features['pids']
    n, d = x.shape
    ptoi, itop = {}, {}
    for i, p in enumerate(pids):
        ptoi[p] = i
        itop[i] = p

    # loop over all the tags
    all_pids, all_scores = {}, {}
    for tag, pids in tags.items():

        if len(pids) == 0:
            continue

        # construct the positive set for this tag
        y = np.zeros(n, dtype=np.float32)
        for pid in pids:
            y[ptoi[pid]] = 1.0

        # classify
        clf = LogisticRegression(C=0.01, max_iter=1000, solver='lbfgs', n_jobs=-1)
        clf.fit(x, y)
        s = clf.decision_function(x)
        sortix = np.argsort(-s)
        pids = [itop[ix] for ix in sortix]
        scores = [100*float(s[ix]) for ix in sortix]

        # filter by time to only recent papers
        deltat = time_delta*60*60*24  # allowed time delta in seconds
        keep = [i for i, pid in enumerate(pids) if (tnow - metas[pid]) < deltat]
        pids, scores = [pids[i] for i in keep], [scores[i] for i in keep]

        # finally exclude the papers we already have tagged
        have = set().union(*tags.values())
        keep = [i for i, pid in enumerate(pids) if pid not in have]
        pids, scores = [pids[i] for i in keep], [scores[i] for i in keep]

        # store results
        all_pids[tag] = pids
        all_scores[tag] = scores

    return all_pids, all_scores

# -----------------------------------------------------------------------------

def render_recommendations(user, tags, tag_pids, tag_scores):
    # render the paper recommendations into the html template

    # first we are going to merge all of the papers / scores together using a MAX
    max_score = {}
    max_source_tag = {}
    for tag in tag_pids:
        for pid, score in zip(tag_pids[tag], tag_scores[tag]):
            max_score[pid] = max(max_score.get(pid, -99999), score)
            if max_score[pid] == score:
                max_source_tag[pid] = tag

    # now we have a dict of pid -> max score. sort by score
    max_score_list = sorted(max_score.items(), key=lambda x: x[1], reverse=True)
    pids, scores = zip(*max_score_list)

    # now render the html for each individual recommendation
    parts = []
    n = min(len(scores), args.num_recommendations)
    for score, pid in zip(scores[:n], pids[:n]):
        p = pdb[pid]
        authors = ', '.join(a['name'] for a in p['authors'])
        # crop the abstract
        summary = p['summary'][:500]
        if len(p['summary']) > 500:
            summary += '...'
        # create the url that will feature this paper on top and also show the most similar papers
        url = f'https://arxiv-sanity-lite.com/?rank=pid&pid={pid}'
        parts.append(f"""
<tr>
<td valign="top"><div class="s">{score:.2f}</div></td>
<td>
<a href="{url}">{p['title']}</a> <div class="f">({max_source_tag[pid]})</div>
<div class="a">{authors}</div>
<div class="u">{summary}</div>
</td>
</tr>
""")

    # render the final html
    out = template

    # render the recommendations
    final = '<table>' + ''.join(parts) + '</table>'
    out = out.replace('__CONTENT__', final)

    # render the stats
    num_papers_tagged = len(set().union(*tags.values()))
    tags_str = ', '.join([f'"{t}" ({len(pids)})' for t, pids in tags.items()])
    stats = (f"We took the {num_papers_tagged} papers across your {len(tags)} tags ({tags_str}) and "
             f"ranked {len(pids)} papers that showed up on arxiv over the last "
             f"{args.time_delta} days using tfidf SVMs over paper abstracts. Below are the "
             f"top {args.num_recommendations} papers. Remember that the more you tag, "
             f"the better this gets:")
    out = out.replace('__STATS__', stats)

    # render the account
    out = out.replace('__ACCOUNT__', user)

    return out

# -----------------------------------------------------------------------------
# send the actual html via sendgrid

def send_email(to: str, html: str):
    assert os.path.isfile('sendgrid_api_key.txt')
    with open('sendgrid_api_key.txt') as f:
        api_key = f.read().strip()

    sg = sendgrid.SendGridAPIClient(api_key=api_key)

    subject = f"{tnow_str} Arxiv Sanity Lite recommendations"
    mail = Mail(
        from_email="admin@arxiv-sanity-lite.com",
        to_emails=to,
        subject=subject,
        html_content=html,
    )

    if not args.dry_run:
        response = sg.send(mail)
        print(response.status_code)

# -----------------------------------------------------------------------------

if __name__ == "__main__":

    parser = argparse.ArgumentParser(description='Sends emails with recommendations')
    parser.add_argument('-n', '--num-recommendations', type=int, default=20, help='number of recommendations to send per person')
    parser.add_argument('-t', '--time-delta', type=int, default=3, help='how recent papers to recommended, in days')
    parser.add_argument('-d', '--dry-run', type=int, default=0, help='if set to 1 do not actually send the emails')
    parser.add_argument('-u', '--user', type=str, default='', help='restrict recommendations only to a single given user (used for debugging)')
    parser.add_argument('-m', '--min-papers', type=int, default=1, help='user must have at least this many papers for us to send recommendations')
    args = parser.parse_args()
    print(args)

    migrate_metas_from_sqlitedict()

    tnow = time.time()
    tnow_str = time.strftime('%b %d', time.localtime(tnow))  # e.g. "Nov 27"

    # read entire db simply into RAM
    with get_tags_db() as tags_db:
        tags = {k: v for k, v in tags_db.items()}

    # read metas as {pid: time_float} — plain values, no unpickling
    with get_metas_db_conn() as mconn:
        metas = dict(mconn.execute("SELECT pid, time FROM metas").fetchall())

    # read entire db simply into RAM
    with get_email_db() as edb:
        emails = {k: v for k, v in edb.items()}

    # read tfidf features into RAM
    features = load_features()

    # keep the papers as only a handle, since this can be larger
    pdb = get_papers_db()

    # iterate all users, create recommendations, send emails
    num_sent = 0
    for user, tags in tags.items():

        # verify that we have an email for this user
        email = emails.get(user, None)
        if not email:
            print(f"skipping user {user}, no email")
            continue
        if args.user and user != args.user:
            print(f"skipping user {user}, not {args.user}")
            continue

        # verify that we have at least one positive example...
        num_papers_tagged = len(set().union(*tags.values()))
        if num_papers_tagged < args.min_papers:
            print(f"skipping user {user}, only has {num_papers_tagged} papers tagged")
            continue

        # calculate the recommendations
        pids, scores = calculate_recommendation(tags, time_delta=args.time_delta)
        if all(len(lst) == 0 for tag, lst in pids.items()):
            print(f"skipping user {user}, no recommendations were produced")
            continue

        # render the html
        print(f"rendering top {args.num_recommendations} recommendations into a report for {user}...")
        html = render_recommendations(user, tags, pids, scores)
        # temporarily for debugging write recommendations to disk for manual inspection
        if os.path.isdir('recco'):
            with open(f'recco/{user}.html', 'w') as f:
                f.write(html)

        # actually send the email
        print("sending email...")
        send_email(email, html)
        num_sent += 1

    print("done.")
    print(f"sent {num_sent} emails")
