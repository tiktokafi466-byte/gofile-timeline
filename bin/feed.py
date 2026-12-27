"""Build data/gofile-feed.json from qualified posts."""
import json
import os

from common import FEED_FILE, ROOT, _atomic_write, jst_iso
from decide import collapse_duplicates, drop_friend_overlap, friend_filter, remember_excluded
from friend import FriendIndex, load_friend_index
from textutil import exclusion_reason, format_text, is_foreign, titles_for_links

PUBLIC_KEYS = [
    "id", "url", "handle", "name", "posted_at", "lang", "impressions", "likes", "reposts",
    "replies", "quotes", "bookmarks", "counted_at", "gofile_links", "text_raw", "text", "gone",
]


def public_post(p):
    q = {k: p.get(k) for k in PUBLIC_KEYS}
    q["gone"] = bool(p.get("gone"))
    q["gofile_links"] = list(p.get("gofile_links") or [])
    q["text"] = format_text(p.get("text_raw") or "")
    for k in ("impressions", "likes", "reposts", "replies", "quotes", "bookmarks"):
        v = q.get(k)
        q[k] = int(v) if isinstance(v, int) and not isinstance(v, bool) else 0
    titles = titles_for_links(q["gofile_links"], p.get("gofile_titles"))
    if titles:
        q["gofile_titles"] = titles
    merged = [str(i) for i in (p.get("merged_ids") or []) if str(i) != str(p.get("id"))]
    if merged:
        q["merged_ids"] = merged
    return q


def apply_retention(st, posts, seen, now, cfg, friend=None):
    phrases = cfg["exclude_phrases"]
    friend = friend or FriendIndex(load_friend_index(cfg.get("friend_feed_url")))
    for pid in list(posts):
        p = posts[pid]
        reason = exclusion_reason(p.get("text_raw") or "", phrases,
                                  extra=(p.get("name") or "") + "\n" + (p.get("handle") or ""))
        if reason:
            remember_excluded(st, posts, seen, pid, reason)
            continue
        if is_foreign(p, p.get("text_raw") or "", cfg):
            remember_excluded(st, posts, seen, pid, "foreign")
            continue
        if p.get("gone"):
            anchor = p.get("_gone_ts") or now.timestamp()
            if now.timestamp() - anchor > cfg["gone_keep_days"] * 86400:
                del posts[pid]
                seen[pid] = "gone-dropped"
            continue
        p["text"] = format_text(p.get("text_raw") or "")
        if p.get("gofile_links"):
            p["qualified"] = True
            seen[pid] = "feed"
        else:
            del posts[pid]
            seen[pid] = "dropped"

    collapse_duplicates(posts, seen)
    # A post that stands on its own must not also be listed as merged into another post
    # (for example an id the friend's feed had folded into a post with other links).
    for pid in list(posts):
        merged = posts[pid].get("merged_ids")
        if not merged:
            continue
        kept = [str(m) for m in merged if str(m) not in posts]
        if kept != [str(m) for m in merged]:
            if kept:
                posts[pid]["merged_ids"] = kept
            else:
                posts[pid].pop("merged_ids", None)
    collapse_duplicates(posts, seen)
    if cfg.get("exclude_friend_overlap", False):
        drop_friend_overlap(st, posts, seen, friend)

    def in_feed(pid):
        p = posts[pid]
        return bool(p.get("qualified") or p.get("gone"))

    feed_ids = [pid for pid in posts if in_feed(pid)]
    if len(feed_ids) > cfg["max_posts"]:
        feed_ids.sort(key=lambda pid: (posts[pid].get("posted_at") or "", pid))
        for pid in feed_ids[:len(feed_ids) - cfg["max_posts"]]:
            del posts[pid]
            seen[pid] = "capped"


def render(generated_at, posts_list):
    body = ",\n".join(json.dumps(p, ensure_ascii=False, separators=(",", ":")) for p in posts_list)
    return '{"generated_at": %s,\n"count": %d,\n"posts": [\n%s\n]}\n' % (
        json.dumps(generated_at), len(posts_list), body)


def build_feed(st, posts, seen, now, cfg, friend=None):
    apply_retention(st, posts, seen, now, cfg, friend)
    ordered = [p for p in posts.values() if p.get("qualified") or p.get("gone")]
    ordered.sort(key=lambda p: (p.get("posted_at") or "", p.get("id") or ""), reverse=True)
    out = [public_post(p) for p in ordered]
    gen = jst_iso(now)
    text = render(gen, out)
    while len(text.encode("utf-8")) > cfg["max_feed_bytes"] and out:
        cut = max(1, len(out) // 50)
        for p in out[-cut:]:
            seen[p["id"]] = "capped"
            posts.pop(p["id"], None)
        out = out[:-cut]
        text = render(gen, out)
    _atomic_write(FEED_FILE, text)
    public_feed = os.path.join(ROOT, "public", "data", "gofile-feed.json")
    if os.path.isdir(os.path.join(ROOT, "public")):
        _atomic_write(public_feed, text)
    return len(out), len(text.encode("utf-8"))
