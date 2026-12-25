#!/usr/bin/env python3
"""Validate data/gofile-feed.json and confirm zero overlap with the friend index."""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import FEED_FILE, load_config  # noqa: E402
from friend import FriendIndex, load_friend_index  # noqa: E402
from textutil import exclusion_reason, format_text, gofile_key, is_gofile, normalize_text  # noqa: E402

TS = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+09:00$")
NUM = re.compile(r"^\d+$")
URLP = re.compile(r"^https://x\.com/[A-Za-z0-9_]{1,15}/status/\d+$")
SECRET = re.compile(r"(gh[pousr]_[A-Za-z0-9]{20,}|AAAAAAAAAAAAAAAAAAAA|auth_token|ct0=|Bearer\s+[A-Za-z0-9])")
PUBLIC = ["id", "url", "handle", "name", "posted_at", "lang", "impressions", "likes", "reposts",
          "replies", "quotes", "bookmarks", "counted_at", "gofile_links", "text_raw", "text", "gone"]


def main(path=FEED_FILE):
    cfg = load_config()
    with open(path, "rb") as fh:
        raw = fh.read()
    errs = []
    if len(raw) > 20 * 1024 * 1024:
        errs.append("file larger than 20MB")
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        errs.append("not utf-8")
        text = ""
    if text and SECRET.search(text):
        errs.append("something that looks like a secret is in the feed")
    try:
        d = json.loads(text) if text else {}
    except json.JSONDecodeError as e:
        print("INVALID: json: %s" % e)
        return 1
    if set(d) != {"generated_at", "count", "posts"}:
        errs.append("top-level keys: %s" % sorted(d))
    if not TS.match(d.get("generated_at", "")):
        errs.append("generated_at format")
    posts = d.get("posts") if isinstance(d.get("posts"), list) else []
    if d.get("count") != len(posts):
        errs.append("count %s != len(posts) %d" % (d.get("count"), len(posts)))
    if len(posts) > cfg["max_posts"]:
        errs.append("more than max_posts")
    ids = set()
    prev = None
    phrases = cfg["exclude_phrases"]
    friend = FriendIndex(load_friend_index(cfg.get("friend_feed_url")))
    seen_links = {}
    for p in posts:
        e = []
        if not isinstance(p, dict):
            errs.append("post is not an object")
            continue
        if not (isinstance(p.get("id"), str) and NUM.match(p["id"])):
            e.append("id")
        if p.get("id") in ids:
            e.append("duplicate id")
        ids.add(p.get("id"))
        if not URLP.match(str(p.get("url") or "")):
            e.append("url")
        if not p.get("handle") or str(p.get("handle")).startswith("@"):
            e.append("handle")
        if not isinstance(p.get("name"), str):
            e.append("name")
        if not isinstance(p.get("lang"), str):
            e.append("lang")
        for k in ("posted_at", "counted_at"):
            if not TS.match(str(p.get(k) or "")):
                e.append(k)
        gone = p.get("gone")
        if gone is not None and not isinstance(gone, bool):
            e.append("gone")
        imp = p.get("impressions")
        if isinstance(imp, bool) or not isinstance(imp, int) or imp < 0:
            e.append("impressions")
        for k in ("likes", "reposts", "replies", "quotes", "bookmarks"):
            v = p.get(k)
            if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                e.append(k)
        links = p.get("gofile_links")
        if not isinstance(links, list) or not links or not all(isinstance(x, str) and is_gofile(x) for x in links):
            e.append("gofile_links")
        else:
            for url in links:
                key = gofile_key(url)
                if key in seen_links:
                    e.append("duplicate gofile link also on %s" % seen_links[key])
                else:
                    seen_links[key] = p.get("id")
        if not isinstance(p.get("text_raw"), str) or not isinstance(p.get("text"), str):
            e.append("text")
        else:
            if p["text"] != format_text(p["text_raw"]):
                e.append("text is not the formatted text_raw")
            if "http://" in p["text"] or "https://" in p["text"] or "www." in p["text"].lower():
                e.append("text still has a url")
        extra = (p.get("name") or "") + "\n" + (p.get("handle") or "")
        why = exclusion_reason(p.get("text_raw") or "", phrases, extra=extra)
        if why:
            e.append("excluded (%s)" % why)
        merged = p.get("merged_ids")
        if merged is not None:
            if (not isinstance(merged, list) or not merged
                    or len(merged) != len(set(merged))
                    or any(not (isinstance(x, str) and NUM.match(x)) or x == p.get("id") or x in ids for x in merged)):
                e.append("merged_ids")
        titles = p.get("gofile_titles")
        if titles is not None:
            if (not isinstance(titles, dict) or not titles
                    or any(not isinstance(k, str) or k not in (links if isinstance(links, list) else [])
                           or not isinstance(v, str) or not v.strip() for k, v in titles.items())):
                e.append("gofile_titles")
        unknown = set(p) - set(PUBLIC) - {"merged_ids", "gofile_titles"}
        if unknown:
            e.append("unknown keys %s" % sorted(unknown))
        overlap = friend.overlap_reason(p)
        if overlap:
            e.append("overlaps friend feed by %s" % overlap)
        key = (p.get("posted_at") or "", p.get("id") or "")
        if prev is not None and key > prev:
            e.append("not newest-first")
        prev = key
        if e:
            errs.append("post %s: %s" % (p.get("id"), ", ".join(e)))
            if len(errs) > 40:
                break
    norms = {}
    for p in posts:
        if not isinstance(p, dict):
            continue
        key = normalize_text(p.get("text") or "")
        if key in norms:
            errs.append("duplicate text %s and %s" % (norms[key], p.get("id")))
        else:
            norms[key] = p.get("id")
        for mid in p.get("merged_ids") or []:
            if mid in ids:
                errs.append("merged id %s is also a post" % mid)
            if str(mid) in friend.ids:
                errs.append("merged id %s overlaps friend feed" % mid)
    for x in errs[:40]:
        print("INVALID:", x)
    if errs:
        print("feed has %d problem(s)" % len(errs))
        return 1
    print("feed OK: %d posts, %.1f KB" % (len(posts), len(raw) / 1024.0))
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
