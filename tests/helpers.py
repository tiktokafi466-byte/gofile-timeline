"""Shared fixtures for collector tests. No network and no gofile.io fetches."""
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(ROOT, "bin")
if BIN not in sys.path:
    sys.path.insert(0, BIN)

JST = timezone(timedelta(hours=9))


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
        f.write("\n")


class TempRoot:
    def __init__(self):
        self.path = tempfile.mkdtemp(prefix="gofile-feed-")
        self._old = os.environ.get("GOFILE_FEED_ROOT")

    def setup(self, config=None, friend_index=None, feed=None):
        os.environ["GOFILE_FEED_ROOT"] = self.path
        for name in ("bin",):
            pass
        os.makedirs(os.path.join(self.path, "data"), exist_ok=True)
        os.makedirs(os.path.join(self.path, "state"), exist_ok=True)
        cfg = {
            "friend_feed_url": "https://example.test/friend.json",
            "timeline": {
                "user_id": "2136489551401242624",
                "username": "kunmov7",
                "max_results": 100,
                "exclude": ["retweets"],
            },
            "require_japanese": True,
            "exclude_phrases": [],
            "account_crawl": {"enabled": True, "max_calls_per_run": 2, "max_pages_per_batch": 3},
            "budget": {"daily_calls": 360, "max_calls_per_round": 20, "max_calls_per_run": 40, "account_reserve": 0},
            "bootstrap_lookback_hours": 6,
            "max_pages_per_run": 30,
        }
        if config:
            cfg.update(config)
        write_json(os.path.join(self.path, "config.json"), cfg)
        write_json(os.path.join(self.path, "state", "friend_index.json"), friend_index or {
            "fetched_at": "2026-12-26T00:00:00+09:00",
            "source_url": cfg["friend_feed_url"],
            "post_count": 0,
            "ids": [],
            "gofile_links": [],
            "texts": [],
        })
        write_json(os.path.join(self.path, "state", "state.json"), {
            "version": 1,
            "timeline": {"since_id": None, "pagination_token": None, "newest_id": None, "oldest_at": None},
            "budget": {"utc_day": None, "used": 0, "reads_left_today": None, "reads_left_minute": None, "observed_at": None, "history": {}},
            "run": None,
            "pending": {},
            "accounts": {"handles": {}, "active": None},
            "excluded_counts": {},
            "errors": [],
            "stats": {"runs": []},
        })
        write_json(os.path.join(self.path, "state", "posts.json"), {})
        write_json(os.path.join(self.path, "state", "seen.json"), {})
        now = datetime.now(JST).strftime("%Y-%m-%dT%H:%M:%S+09:00")
        feed_obj = feed or {"generated_at": now, "count": 0, "posts": []}
        with open(os.path.join(self.path, "data", "gofile-feed.json"), "w", encoding="utf-8") as f:
            json.dump(feed_obj, f, ensure_ascii=False)
            f.write("\n")
        self.reload_modules()
        return self.path

    def reload_modules(self):
        for name in list(sys.modules):
            if name in ("common", "textutil", "friend", "accounts", "decide", "feed", "plan", "ingest", "validate"):
                del sys.modules[name]

    def cleanup(self):
        if self._old is None:
            os.environ.pop("GOFILE_FEED_ROOT", None)
        else:
            os.environ["GOFILE_FEED_ROOT"] = self._old
        shutil.rmtree(self.path, ignore_errors=True)
        self.reload_modules()


def x_post(pid, text, handle="alice", name="Alice", lang="ja", impressions=10, urls=None, created="2026-12-25T12:00:00.000Z"):
    urls = urls or []
    entities = {"urls": []}
    for i, item in enumerate(urls):
        if isinstance(item, str):
            item = {"expanded_url": item}
        short = item.get("url") or ("https://t.co/x%d" % i)
        expanded = item.get("expanded_url")
        entities["urls"].append({
            "url": short,
            "expanded_url": expanded,
            "display_url": expanded.replace("https://", "") if expanded else "",
            "title": item.get("title") or "",
        })
        if short not in text and expanded:
            text = text + " " + short
    return {
        "id": str(pid),
        "author_id": "u-" + handle,
        "created_at": created,
        "lang": lang,
        "text": text,
        "entities": entities,
        "public_metrics": {
            "impression_count": impressions,
            "like_count": 1,
            "retweet_count": 0,
            "reply_count": 0,
            "quote_count": 0,
            "bookmark_count": 0,
        },
    }


def x_user(handle="alice", name="Alice"):
    return {"id": "u-" + handle, "username": handle, "name": name}


def timeline_payload(posts, users=None, next_token=None):
    users = users or [x_user()]
    meta = {"result_count": len(posts)}
    if posts:
        meta["newest_id"] = posts[0]["id"]
        meta["oldest_id"] = posts[-1]["id"]
    if next_token:
        meta["next_token"] = next_token
    return {"data": posts, "includes": {"users": users}, "meta": meta}
