"""
Utils for dealing with arxiv API and related processing
"""

import time
import logging
from collections import OrderedDict

import httpx
import feedparser

logger = logging.getLogger(__name__)


def get_response(search_query: str, start_index: int = 0) -> bytes:
    """ pings arxiv.org API to fetch a batch of 100 papers """
    base_url = 'http://export.arxiv.org/api/query?'
    query = f'search_query={search_query}&sortBy=lastUpdatedDate&start={start_index}&max_results=100'
    url = base_url + query
    logger.debug(f"Searching arxiv: {url}")
    response = httpx.get(url, timeout=30, follow_redirects=True)
    response.raise_for_status()
    return response.content


def encode_feedparser_dict(d):
    """ helper function to strip feedparser objects using a deep copy """
    if isinstance(d, (feedparser.FeedParserDict, dict)):
        return {k: encode_feedparser_dict(d[k]) for k in d.keys()}
    elif isinstance(d, list):
        return [encode_feedparser_dict(k) for k in d]
    else:
        return d


def parse_arxiv_url(url: str) -> tuple[str, str, int]:
    """
    examples is http://arxiv.org/abs/1512.08756v2
    we want to extract the raw id (1512.08756) and the version (2)
    """
    ix = url.rfind('/')
    assert ix >= 0, f'bad url: {url}'
    idv = url[ix+1:]  # extract just the id (and the version)
    parts = idv.split('v')
    assert len(parts) == 2, f'error splitting id and version in idv string: {idv}'
    return idv, parts[0], int(parts[1])


def parse_response(response: bytes) -> list[dict]:
    out = []
    parse = feedparser.parse(response)
    for e in parse.entries:
        j = encode_feedparser_dict(e)
        # extract / parse id information
        idv, rawid, version = parse_arxiv_url(j['id'])
        j['_idv'] = idv
        j['_id'] = rawid
        j['_version'] = version
        j['_time'] = time.mktime(j['updated_parsed'])
        j['_time_str'] = time.strftime('%b %d %Y', j['updated_parsed'])
        # delete apparently spurious and redundant information
        j.pop('summary_detail', None)
        j.pop('title_detail', None)
        out.append(j)
    return out


def filter_latest_version(idvs: list[str]) -> list[str]:
    """
    for each idv filter the list down to only the most recent version
    """
    pid_to_v: dict[str, int] = OrderedDict()
    for idv in idvs:
        pid, v = idv.split('v')
        pid_to_v[pid] = max(int(v), pid_to_v.get(pid, 0))

    return [f"{pid}v{v}" for pid, v in pid_to_v.items()]
