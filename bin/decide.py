"""Qualify collected posts, optionally drop friend-feed overlap, and merge local duplicates."""
from common import as_int, jst_iso, parse_iso
from friend import FriendIndex
from textutil import (
    collect_gofile_links, collect_gofile_titles, context_text, exclusion_reason,
    expand_text, format_text, gofile_key, is_foreign, is_retweet, merge_titles,
    normalize_text, post_body,
)


def status_url(handle, pid):
    return "https://x.com/%s/status/%s" % (handle or "i", pid)


def author_of(post, users):
    users = users or {}
    author = users.get(str(post.get("author_id") or "")) or {}
    if not author and isinstance(post.get("author"), dict):
        author = post["author"]
    return author


def apply_metrics(p, post, counted_at):
    pm = post.get("public_metrics") or {}
    if not isinstance(pm, dict) or not pm:
        return False
    mapping = (
        ("impressions", ("impression_count",)),
        ("likes", ("like_count",)),
        ("reposts", ("repost_count", "retweet_count")),
        ("replies", ("reply_count",)),
        ("quotes", ("quote_count",)),
        ("bookmarks", ("bookmark_count",)),
    )
    changed = False
    for dest, keys in mapping:
        for k in keys:
            n = as_int(pm.get(k)) if k in pm else None
            if n is not None:
                p[dest] = n
                changed = True
                break
    if changed:
        p["counted_at"] = jst_iso(counted_at)
        p["_counted_ts"] = int(counted_at.timestamp())
    return changed


def record_from_post(post, users, counted_at):
    text, urls = post_body(post)
    text_raw, links = expand_text(text, urls)
    for link in collect_gofile_links(post):
        if link not in links:
            links.append(link)
    author = author_of(post, users)
    handle = author.get("username") or ""
    created = parse_iso(post.get("created_at")) or counted_at
    pid = str(post["id"])
    rec = {
        "id": pid,
        "handle": handle,
        "name": author.get("name") or "",
        "user_id": str(post.get("author_id") or author.get("id") or ""),
        "posted_at": jst_iso(created),
        "lang": post.get("lang") or "",
        "impressions": 0,
        "likes": 0,
        "reposts": 0,
        "replies": 0,
        "quotes": 0,
        "bookmarks": 0,
        "counted_at": jst_iso(counted_at),
        "_counted_ts": int(counted_at.timestamp()),
        "gofile_links": links,
        "gofile_titles": collect_gofile_titles(post),
        "text_raw": text_raw,
        "gone": False,
        "url": status_url(handle, pid),
    }
    apply_metrics(rec, post, counted_at)
    for k in ("impressions", "likes", "reposts", "replies", "quotes", "bookmarks"):
        if rec.get(k) is None:
            rec[k] = 0
    return rec


def remember_excluded(st, posts, seen, pid, reason):
    pid = str(pid)
    posts.pop(pid, None)
    prev = str(seen.get(pid, ""))
    if not prev.startswith("excluded:"):
        counts = st.setdefault("excluded_counts", {})
        counts[reason] = int(counts.get(reason, 0)) + 1
    seen[pid] = "excluded:" + reason


def _norm_of(post):
    if post.get("norm"):
        return post["norm"]
    return normalize_text(post.get("text_raw") or post.get("text") or "")


def _link_keys(post):
    keys = set()
    for url in post.get("gofile_links") or []:
        key = gofile_key(url) if isinstance(url, str) else None
        if key:
            keys.add(key)
    return keys


def _merge_into(keep, other, posts, seen):
    merged = list(posts[keep].get("merged_ids") or [])
    oid = other.get("id")
    for mid in [oid] + list(other.get("merged_ids") or []):
        if mid and mid != keep and mid not in merged:
            merged.append(str(mid))
    if other.get("gofile_titles"):
        posts[keep]["gofile_titles"] = merge_titles(posts[keep].get("gofile_titles"), other.get("gofile_titles"))
    kept_links = list(posts[keep].get("gofile_links") or [])
    for link in other.get("gofile_links") or []:
        if link not in kept_links:
            kept_links.append(link)
    posts[keep]["gofile_links"] = kept_links
    posts.pop(str(oid), None)
    seen[str(oid)] = "merged"
    posts[keep]["merged_ids"] = merged
    seen[keep] = "feed"


def collapse_duplicates(posts, seen):
    """Fold posts that are the same post content: same normalized text AND a shared gofile.io URL.

    Two different posts are never folded just because they share a short caption such as
    "配布" while pointing at different gofile.io links, and posts that share one gofile.io
    link but have different text stay separate (the friend's feed counts those separately).
    The representative is the one with more impressions. Other ids go on merged_ids.
    """
    changed = True
    while changed:
        changed = False
        groups = {}
        for pid, post in list(posts.items()):
            if not post.get("qualified") or post.get("gone"):
                continue
            key = _norm_of(post)
            post["norm"] = key
            if not key:
                continue
            for link in _link_keys(post):
                groups.setdefault((key, link), []).append(pid)
        for ids in groups.values():
            uniq = []
            for pid in ids:
                if pid in posts and pid not in uniq:
                    uniq.append(pid)
            if len(uniq) < 2:
                continue
            uniq.sort(key=lambda i: ((posts[i].get("impressions") or 0), posts[i].get("posted_at") or ""), reverse=True)
            keep = uniq[0]
            for oid in uniq[1:]:
                if oid not in posts or keep not in posts:
                    continue
                _merge_into(keep, posts[oid], posts, seen)
                changed = True
            if changed:
                break


def friend_filter(friend, cfg):
    """Return the friend index only when friend-feed exclusion is switched on."""
    if cfg is not None and not cfg.get("exclude_friend_overlap", False):
        return None
    return friend


def drop_friend_overlap(st, posts, seen, friend):
    friend = friend or FriendIndex()
    dropped = 0
    for pid in list(posts):
        post = posts[pid]
        probe = dict(post)
        probe["text"] = format_text(post.get("text_raw") or post.get("text") or "")
        why = friend.overlap_reason(probe)
        if not why:
            # Also check merged ids already stored on this post.
            for mid in post.get("merged_ids") or []:
                if str(mid) in friend.ids:
                    why = "merged_id"
                    break
        if why:
            remember_excluded(st, posts, seen, pid, "friend")
            dropped += 1
    return dropped


def classify_post(post, phrases, users=None, cfg=None, friend=None):
    friend = friend_filter(friend, cfg)
    if is_retweet(post):
        return "repost", None
    blob = context_text(post)
    author = author_of(post, users)
    extra = (author.get("name") or "") + "\n" + (author.get("username") or "")
    reason = exclusion_reason(blob, phrases, extra=extra)
    if reason:
        return "excluded", reason
    if is_foreign(post, blob, cfg):
        return "excluded", "foreign"
    links = collect_gofile_links(post)
    if not links:
        return "no-gofile", None
    rec_probe = {
        "id": str(post.get("id") or ""),
        "gofile_links": links,
        "text_raw": post_body(post)[0],
        "text": format_text(post_body(post)[0]),
    }
    if friend and friend.overlaps(rec_probe):
        return "excluded", "friend"
    return "ready", None


def accept_ready(st, posts, seen, rec, now, cfg, friend=None):
    friend = friend_filter(friend, cfg)
    pid = str(rec["id"])
    reason = exclusion_reason(
        rec.get("text_raw") or "",
        cfg["exclude_phrases"],
        extra=(rec.get("name") or "") + "\n" + (rec.get("handle") or ""),
    )
    if reason:
        remember_excluded(st, posts, seen, pid, reason)
        return "excluded"
    if is_foreign(rec, rec.get("text_raw") or "", cfg):
        remember_excluded(st, posts, seen, pid, "foreign")
        return "excluded"
    if not rec.get("gofile_links"):
        posts.pop(pid, None)
        seen[pid] = "no-gofile"
        return "no-gofile"
    rec = dict(rec)
    rec["id"] = pid
    rec["text"] = format_text(rec.get("text_raw") or "")
    rec["norm"] = normalize_text(rec.get("text_raw") or "")
    rec["gone"] = False
    rec.pop("_gone_ts", None)
    if friend and friend.overlaps(rec):
        remember_excluded(st, posts, seen, pid, "friend")
        return "excluded"
    rec["qualified"] = True
    posts[pid] = rec
    seen[pid] = "feed"
    collapse_duplicates(posts, seen)
    if pid not in posts:
        return "merged"
    if friend and friend.overlaps(posts[pid]):
        remember_excluded(st, posts, seen, pid, "friend")
        return "excluded"
    return "feed"


def refresh_existing(st, posts, seen, post, users, now, cfg, friend=None):
    friend = friend_filter(friend, cfg)
    pid = str(post["id"])
    p = posts[pid]
    author = author_of(post, users)
    text, urls = post_body(post)
    extra = (author.get("name") or p.get("name") or "") + "\n" + (author.get("username") or p.get("handle") or "")
    reason = exclusion_reason(text or p.get("text_raw") or "", cfg["exclude_phrases"], extra=extra)
    if reason:
        remember_excluded(st, posts, seen, pid, reason)
        return "excluded"
    if is_foreign(post, text or p.get("text_raw") or "", cfg):
        remember_excluded(st, posts, seen, pid, "foreign")
        return "excluded"
    apply_metrics(p, post, now)
    text_raw, links = expand_text(text, urls)
    for link in collect_gofile_links(post):
        if link not in links:
            links.append(link)
    if links:
        p["gofile_links"] = links
    new_titles = collect_gofile_titles(post)
    if new_titles:
        p["gofile_titles"] = merge_titles(p.get("gofile_titles"), new_titles)
    if text_raw and len(text_raw) >= len(p.get("text_raw") or ""):
        p["text_raw"] = text_raw
    if author.get("username"):
        p["handle"] = author["username"]
        p["url"] = status_url(p["handle"], pid)
    if author.get("name"):
        p["name"] = author["name"]
    if post.get("lang"):
        p["lang"] = post["lang"]
    p["text"] = format_text(p.get("text_raw") or "")
    p["norm"] = normalize_text(p.get("text_raw") or "")
    p["gone"] = False
    p.pop("_gone_ts", None)
    if friend and friend.overlaps(p):
        remember_excluded(st, posts, seen, pid, "friend")
        return "excluded"
    p["qualified"] = True
    seen[pid] = "feed"
    collapse_duplicates(posts, seen)
    return "merged" if seen.get(pid) == "merged" else "feed"


def handle_found_post(st, posts, seen, post, users, now, cfg, friend=None):
    if not isinstance(post, dict) or post.get("id") is None:
        return "skip"
    pid = str(post["id"])
    if pid in posts:
        return refresh_existing(st, posts, seen, post, users, now, cfg, friend)
    if pid in seen and pid not in posts and seen.get(pid) != "no-gofile":
        return "seen"
    action, info = classify_post(post, cfg["exclude_phrases"], users, cfg, friend)
    if action == "repost":
        posts.pop(pid, None)
        seen[pid] = "repost"
        return "repost"
    if action == "excluded":
        remember_excluded(st, posts, seen, pid, info)
        return "excluded"
    if action == "no-gofile":
        posts.pop(pid, None)
        seen[pid] = "no-gofile"
        return "no-gofile"
    return accept_ready(st, posts, seen, record_from_post(post, users, now), now, cfg, friend)
