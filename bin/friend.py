"""Sync the friend's public gofile feed and build a local overlap index.

The remote JSON is fetched with the standard library. gofile.io URLs inside
that feed are never opened. If the fetch fails, the cached index is reused.
"""
import json
import os
import urllib.error
import urllib.request

from common import FRIEND_INDEX_FILE, _atomic_write, _read_json, jst_iso, log, now_utc
from textutil import gofile_key, normalize_text

USER_AGENT = "gofile-timeline-collector/1.0"


def empty_index(source_url):
    return {
        "fetched_at": None,
        "source_url": source_url,
        "post_count": 0,
        "ids": [],
        "gofile_links": [],
        "texts": [],
    }


def load_friend_index(source_url=None):
    data = _read_json(FRIEND_INDEX_FILE, None)
    if not isinstance(data, dict):
        return empty_index(source_url or "")
    data.setdefault("ids", [])
    data.setdefault("gofile_links", [])
    data.setdefault("texts", [])
    data.setdefault("post_count", len(data.get("ids") or []))
    if source_url and not data.get("source_url"):
        data["source_url"] = source_url
    return data


def index_from_feed(feed, source_url, fetched_at=None):
    ids = set()
    links = set()
    texts = set()
    posts = feed.get("posts") if isinstance(feed, dict) else None
    if not isinstance(posts, list):
        posts = []
    for post in posts:
        if not isinstance(post, dict):
            continue
        pid = post.get("id")
        if pid is not None and str(pid):
            ids.add(str(pid))
        for mid in post.get("merged_ids") or []:
            if mid is not None and str(mid):
                ids.add(str(mid))
        for url in post.get("gofile_links") or []:
            key = gofile_key(url) if isinstance(url, str) else None
            if key:
                links.add(key)
        for field in ("text", "text_raw"):
            key = normalize_text(post.get(field) or "")
            if key:
                texts.add(key)
    return {
        "fetched_at": fetched_at,
        "source_url": source_url,
        "post_count": len(posts),
        "ids": sorted(ids, key=lambda s: int(s) if s.isdigit() else s),
        "gofile_links": sorted(links),
        "texts": sorted(texts),
    }


def fetch_friend_feed(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    return json.loads(raw.decode("utf-8"))


def save_friend_index(index):
    _atomic_write(FRIEND_INDEX_FILE, json.dumps(index, ensure_ascii=False, indent=1) + "\n")


def sync_friend_index(cfg, fetch=None):
    """Fetch the friend feed and rewrite the cache. Fall back to cache on failure."""
    url = cfg.get("friend_feed_url") or ""
    cached = load_friend_index(url)
    fetcher = fetch or fetch_friend_feed
    try:
        feed = fetcher(url)
        if not isinstance(feed, dict) or not isinstance(feed.get("posts"), list):
            raise ValueError("friend feed is not a posts object")
        index = index_from_feed(feed, url, fetched_at=jst_iso(now_utc()))
        save_friend_index(index)
        log("friend index: %d posts, %d ids, %d links, %d texts" % (
            index["post_count"], len(index["ids"]), len(index["gofile_links"]), len(index["texts"])))
        return index, False
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError, json.JSONDecodeError, OSError) as exc:
        log("WARN: friend feed fetch failed (%s); using cached index" % exc)
        if cached.get("ids") or cached.get("gofile_links") or cached.get("texts") or cached.get("fetched_at"):
            return cached, True
        log("WARN: no cached friend index is available")
        return cached, True


class FriendIndex:
    def __init__(self, data=None):
        data = data or {}
        self.ids = set(str(x) for x in (data.get("ids") or []))
        self.links = set(str(x) for x in (data.get("gofile_links") or []))
        self.texts = set(str(x) for x in (data.get("texts") or []) if str(x))

    def overlap_reason(self, post):
        if not isinstance(post, dict):
            return None
        pid = str(post.get("id") or "")
        if pid and pid in self.ids:
            return "id"
        for mid in post.get("merged_ids") or []:
            if str(mid) in self.ids:
                return "merged_id"
        for url in post.get("gofile_links") or []:
            key = gofile_key(url) if isinstance(url, str) else None
            if key and key in self.links:
                return "gofile"
        for field in ("text", "text_raw"):
            key = normalize_text(post.get(field) or "")
            if key and key in self.texts:
                return "text"
        return None

    def overlaps(self, post):
        return self.overlap_reason(post) is not None
