#!/usr/bin/env python3
"""Merge X result files into state, rewrite the feed, print the next plan.

  bin/ingest.py C1=<path> C2=<path>
  bin/ingest.py --rebuild
  bin/ingest.py --reads-left=MIN/TODAY

gofile.io is never opened. Friend-feed overlap is dropped before the feed is written.
"""
import json
import os
import re
import sys

from accounts import enqueue_from_posts, note_crawl_page
from common import (PLAN_FILE, Lock, budget_roll, jst_iso, load_all, load_config, log, now_utc,
                    parse_iso, read_raw, report_calls, save_all, snowflake_time)
from decide import handle_found_post
from feed import build_feed
from friend import FriendIndex, load_friend_index, sync_friend_index


def err(st, msg):
    log("WARN:", msg)
    st["errors"] = (st.get("errors") or [])[-29:] + [{"at": jst_iso(now_utc()), "msg": msg[:500]}]


def attach_quoted(post, obj):
    if not isinstance(post, dict):
        return post
    inc = (obj or {}).get("includes") or {}
    by_id = {}
    for t in (inc.get("tweets") or []) + (inc.get("posts") or []):
        if isinstance(t, dict) and t.get("id") is not None:
            by_id[str(t["id"])] = t
    found = []
    for r in (post.get("referenced_tweets") or post.get("referenced_posts") or []):
        if isinstance(r, dict) and r.get("type") == "quoted":
            t = by_id.get(str(r.get("id") or ""))
            if t:
                found.append(t)
    if found:
        post["_quoted"] = found
    return post


def users_of(obj):
    out = {}
    for u in ((obj.get("includes") or {}).get("users") or []):
        if isinstance(u, dict) and u.get("id") is not None:
            out[str(u["id"])] = u
    return out


def _newest_id(ids, meta):
    cands = [str(x) for x in (meta.get("newest_id"),) if x and str(x).isdigit()]
    cands += [i for i in ids if str(i).isdigit()]
    if not cands:
        return None
    return max(cands, key=lambda s: int(s))


def _post_time(post):
    created = parse_iso(post.get("created_at"))
    if created is not None:
        return created
    return snowflake_time(post.get("id"))


def page_reached_lookback(data, now, cfg, st):
    """On a first sweep with no since_id, stop after bootstrap_lookback_hours."""
    if (st.get("timeline") or {}).get("since_id"):
        return False, None
    late = float(cfg["bootstrap_lookback_hours"]) * 3600.0
    oldest = None
    reached = False
    for post in data or []:
        created = _post_time(post)
        if created is None:
            continue
        if oldest is None or created < oldest:
            oldest = created
        if (now - created).total_seconds() > late:
            reached = True
    return reached, oldest


def absorb_timeline(st, posts, seen, obj, now, cfg, spec, run, friend):
    data = [p for p in (obj.get("data") or []) if isinstance(p, dict)]
    users = users_of(obj)
    ids = [str(p["id"]) for p in data if p.get("id") is not None]
    counts = {}
    before_posts = set(posts)
    for p in data:
        action = handle_found_post(st, posts, seen, attach_quoted(p, obj), users, now, cfg, friend)
        counts[action] = counts.get(action, 0) + 1
        if action == "feed" and str(p.get("id")) not in before_posts:
            run["new_posts"] = int(run.get("new_posts") or 0) + 1
    meta = obj.get("meta") if isinstance(obj.get("meta"), dict) else {}
    if "meta" not in obj and "data" not in obj:
        err(st, "timeline returned no meta/data")
        return counts
    token = meta.get("next_token") or meta.get("pagination_token")
    newest = _newest_id(ids, meta)
    tl = st.setdefault("timeline", {})
    if newest:
        prev = tl.get("newest_id")
        cands = [x for x in (newest, prev, run.get("sweep_newest_id")) if x and str(x).isdigit()]
        tl["newest_id"] = max(cands, key=lambda s: int(s))
        run["sweep_newest_id"] = tl["newest_id"]
    run["pages"] = int(run.get("pages") or 0) + 1
    too_old, oldest_at = page_reached_lookback(data, now, cfg, st)
    if oldest_at:
        tl["oldest_at"] = jst_iso(oldest_at)
    reached_cap = int(run.get("pages") or 0) >= cfg["max_pages_per_run"]
    if not token or not data or too_old or reached_cap:
        tl["pagination_token"] = None
        if tl.get("newest_id"):
            tl["since_id"] = tl["newest_id"]
        run["timeline_done"] = True
    else:
        tl["pagination_token"] = token
        run["timeline_done"] = False
    log("timeline page: %d posts, next=%s, too_old=%s, %s" % (len(ids), bool(token and not run["timeline_done"]), too_old, counts))
    return counts


def absorb_account(st, posts, seen, obj, now, cfg, spec, run, friend):
    data = [p for p in (obj.get("data") or []) if isinstance(p, dict)]
    users = users_of(obj)
    counts = {}
    before_posts = set(posts)
    for p in data:
        action = handle_found_post(st, posts, seen, attach_quoted(p, obj), users, now, cfg, friend)
        counts[action] = counts.get(action, 0) + 1
        if action == "feed" and str(p.get("id")) not in before_posts:
            run["new_posts"] = int(run.get("new_posts") or 0) + 1
    meta = obj.get("meta") if isinstance(obj.get("meta"), dict) else {}
    if "meta" not in obj and "data" not in obj:
        err(st, "account crawl returned no meta/data")
        return counts
    token = meta.get("next_token") or meta.get("pagination_token")
    if not data:
        token = None
    note_crawl_page(st, cfg, token, jst_iso(now))
    run["account_calls"] = int(run.get("account_calls") or 0) + 1
    enqueue_from_posts(st, posts)
    log("account crawl: %d posts, next=%s, %s" % (len(data), bool(token), counts))
    return counts


def main():
    cfg = load_config()
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    rebuild = "--rebuild" in sys.argv
    with Lock():
        st, posts, seen = load_all(cfg)
        now = now_utc()
        b = budget_roll(st, now)
        run = st.get("run") or {}
        index, _fallback = sync_friend_index(cfg) if not rebuild else (load_friend_index(cfg.get("friend_feed_url")), False)
        friend = FriendIndex(index)
        try:
            plan = json.load(open(PLAN_FILE, encoding="utf-8"))
        except FileNotFoundError:
            plan = {"calls": {}}
        for a in sys.argv[1:]:
            m = re.match(r"--reads-left=(\d+)/(\d+)$", a)
            if m:
                b["reads_left_minute"], b["reads_left_today"] = int(m.group(1)), int(m.group(2))
                b["observed_at"] = jst_iso(now)
        loaded = []
        if not rebuild:
            for a in args:
                if "=" not in a:
                    sys.exit("argument must be CALL_ID=FILE, got %r" % a)
                cid, path = a.split("=", 1)
                spec = (plan.get("calls") or {}).get(cid)
                if not spec:
                    err(st, "unknown call id %s (not in current plan) - skipped" % cid)
                    continue
                if not os.path.exists(path):
                    err(st, "missing file for %s: %s" % (cid, path))
                    continue
                obj, rmin, rday, raw = read_raw(path)
                b["used"] = int(b.get("used") or 0) + 1
                run["used"] = int(run.get("used") or 0) + 1
                if rday is not None:
                    b["reads_left_today"] = rday
                    b["reads_left_minute"] = rmin
                    b["observed_at"] = jst_iso(now)
                if obj is None:
                    err(st, "%s (%s) returned no usable JSON: %s" % (cid, spec.get("kind"), raw[:300].replace("\n", " ")))
                    continue
                loaded.append((cid, spec, obj))
            for cid, spec, obj in loaded:
                if spec.get("kind") == "timeline":
                    absorb_timeline(st, posts, seen, obj, now, cfg, spec, run, friend)
                elif spec.get("kind") == "account":
                    absorb_account(st, posts, seen, obj, now, cfg, spec, run, friend)
                else:
                    err(st, "unknown call kind for %s" % cid)
            if loaded:
                run["round"] = int(run.get("round") or 0) + 1
            st["run"] = run or None

        n_posts, size = build_feed(st, posts, seen, now, cfg, friend)
        enqueue_from_posts(st, posts)
        from accounts import crawl_backlog
        crawl_pending, crawl_done = crawl_backlog(st)
        log("summary: files %d, feed %d posts (%.1f KB), crawl %d pending/%d done, excluded %s, today %d/%d"
            % (len(loaded), n_posts, size / 1024.0, crawl_pending, crawl_done,
               json.dumps(st.get("excluded_counts") or {}, ensure_ascii=False),
               b.get("used") or 0, cfg["budget"]["daily_calls"]))
        if rebuild or "--no-plan" in sys.argv:
            report_calls(st.get("run"))
        else:
            from plan import print_plan
            print_plan(st, posts, now, cfg)
        save_all(st, posts, seen)


if __name__ == "__main__":
    main()
