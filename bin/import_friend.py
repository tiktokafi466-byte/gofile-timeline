#!/usr/bin/env python3
"""Merge posts from the friend's public feed JSON into local state.

  bin/import_friend.py                 fetch the friend feed (read-only) and merge
  bin/import_friend.py --file PATH     merge from a saved copy of that JSON
  bin/import_friend.py --dry-run       report only, write nothing

Existing posts are kept. A friend post is skipped when its id (or one of its
merged_ids) is already a post or already folded into one, or when it was
previously folded into another post here. Safety filters (minor / voyeur /
nonconsent / configured phrases) still apply. The Japanese-only filter is not
applied to imported posts, because the friend's feed already published them.
gofile.io URLs are never opened. The friend's repository is never modified.
"""
import json
import sys

from common import Lock, jst_iso, load_all, load_config, log, now_utc, save_all
from decide import collapse_duplicates
from feed import build_feed
from friend import fetch_friend_feed, index_from_feed, save_friend_index
from textutil import exclusion_reason, format_text, normalize_text

COPY_KEYS = [
    "id", "url", "handle", "name", "posted_at", "lang", "impressions", "likes", "reposts",
    "replies", "quotes", "bookmarks", "counted_at", "gofile_links", "gofile_titles",
    "text_raw", "text", "gone", "merged_ids",
]


def represented_ids(posts, seen):
    ids = set(str(k) for k in posts)
    for p in posts.values():
        for mid in p.get("merged_ids") or []:
            ids.add(str(mid))
    for pid, status in (seen or {}).items():
        if status == "merged":
            ids.add(str(pid))
    return ids


def merge_friend_feed(feed, st, posts, seen, cfg, now=None):
    now = now or now_utc()
    stats = {"friend_posts": 0, "added": 0, "already": 0, "safety_excluded": 0, "invalid": 0}
    src = feed.get("posts") if isinstance(feed, dict) else None
    if not isinstance(src, list):
        raise ValueError("friend feed has no posts list")
    stats["friend_posts"] = len(src)
    have = represented_ids(posts, seen)
    for fp in src:
        if not isinstance(fp, dict) or fp.get("id") is None:
            stats["invalid"] += 1
            continue
        pid = str(fp["id"])
        mids = [str(x) for x in (fp.get("merged_ids") or [])]
        if pid in have or any(m in have for m in mids):
            stats["already"] += 1
            continue
        links = [u for u in (fp.get("gofile_links") or []) if isinstance(u, str)]
        if not links:
            stats["invalid"] += 1
            continue
        extra = (fp.get("name") or "") + "\n" + (fp.get("handle") or "")
        reason = exclusion_reason(fp.get("text_raw") or "", cfg.get("exclude_phrases") or [], extra=extra)
        if reason:
            stats["safety_excluded"] += 1
            prev = str(seen.get(pid, ""))
            if not prev.startswith("excluded:"):
                counts = st.setdefault("excluded_counts", {})
                counts[reason] = int(counts.get(reason, 0)) + 1
            seen[pid] = "excluded:" + reason
            continue
        rec = {k: fp[k] for k in COPY_KEYS if k in fp}
        rec["id"] = pid
        rec["gofile_links"] = links
        rec["text_raw"] = rec.get("text_raw") or ""
        rec["text"] = format_text(rec["text_raw"])
        rec["norm"] = normalize_text(rec["text_raw"])
        rec["gone"] = bool(rec.get("gone"))
        rec["qualified"] = True
        rec["imported_from"] = "friend"
        for k in ("impressions", "likes", "reposts", "replies", "quotes", "bookmarks"):
            v = rec.get(k)
            rec[k] = int(v) if isinstance(v, int) and not isinstance(v, bool) else 0
        if mids:
            rec["merged_ids"] = mids
        posts[pid] = rec
        seen[pid] = "feed"
        have.add(pid)
        have.update(mids)
        stats["added"] += 1
    collapse_duplicates(posts, seen)
    return stats


def main(argv):
    cfg = load_config()
    path = None
    if "--file" in argv:
        path = argv[argv.index("--file") + 1]
    dry = "--dry-run" in argv
    url = cfg.get("friend_feed_url")
    if path:
        with open(path, encoding="utf-8") as f:
            feed = json.load(f)
    else:
        feed = fetch_friend_feed(url)
    with Lock():
        st, posts, seen = load_all(cfg)
        now = now_utc()
        before = sum(1 for p in posts.values() if p.get("qualified") or p.get("gone"))
        stats = merge_friend_feed(feed, st, posts, seen, cfg, now)
        index = index_from_feed(feed, url, fetched_at=jst_iso(now))
        if dry:
            stats.update({"before": before, "dry_run": True,
                          "after_state": sum(1 for p in posts.values() if p.get("qualified") or p.get("gone"))})
            print(json.dumps(stats, ensure_ascii=False))
            return 0
        save_friend_index(index)
        n, _size = build_feed(st, posts, seen, now, cfg)
        st["friend_import"] = dict(stats, at=jst_iso(now), before=before, feed_count=n,
                                   friend_generated_at=feed.get("generated_at"))
        save_all(st, posts, seen)
    stats.update({"before": before, "feed_count": n, "friend_count": index.get("post_count")})
    print(json.dumps(stats, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
