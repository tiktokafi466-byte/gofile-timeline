#!/usr/bin/env python3
"""Print the X calls for this round as one JSON object on stdout.

  bin/plan.py --new-run
  bin/plan.py --new-run --max-calls N

The scripts never call X. An agent runs the printed calls with the X MCP tools
and passes the result files to bin/ingest.py.

Sources, all planned on every run:
  timeline  get_users_timeline for the configured user (user-X), retweets excluded
  top       search_posts_all (x) sort_order "relevancy"  -- X search "Top"
  latest    search_posts_all (x) sort_order "recency"    -- X search "Latest"
since_id and pagination tokens live in state/state.json so a run can resume
without missing pages. Optional account-history crawl uses search_posts_all
after the three main sources for this run are done.
"""
import json
import sys
from datetime import timedelta
import uuid

from accounts import (crawl_arguments, crawl_enabled, enqueue_from_posts,
                      max_crawl_calls_per_run, start_next_batch)
from common import (PLAN_FILE, POST_FIELDS, SEARCH_EXPANSIONS, TIMELINE_EXPANSIONS,
                    USER_FIELDS, Lock, _atomic_write, budget_remaining_today, budget_roll,
                    jst_iso, load_all, load_config, log, minute_cap, now_utc, report_calls,
                    save_all)
from friend import sync_friend_index

SEARCH_ARGS = {
    "post.fields": POST_FIELDS,
    "expansions": SEARCH_EXPANSIONS,
    "user.fields": USER_FIELDS,
}


def start_run(st, now, cfg, cap=None):
    rem = budget_remaining_today(st, cfg, now)
    allowance = min(cfg["budget"]["max_calls_per_run"], rem)
    if cap is not None:
        allowance = min(allowance, cap)
    st["run"] = {
        "id": now.strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6],
        "started_at": jst_iso(now),
        "allowance": allowance,
        "used": 0,
        "round": 0,
        "pages": 0,
        "timeline_done": False,
        "top_done": not cfg["search_sources"]["top"]["enabled"],
        "latest_done": not cfg["search_sources"]["latest"]["enabled"],
        "top_pages": 0,
        "latest_pages": 0,
        "by_source": {},
        "new_posts": 0,
        "account_calls": 0,
        "closed": False,
        "sweep_newest_id": (st.get("timeline") or {}).get("newest_id"),
    }
    return st["run"]


def timeline_arguments(st, cfg, paging=False):
    tl = cfg["timeline"]
    args = {
        "id": tl["user_id"],
        "max_results": tl["max_results"],
        "exclude": list(tl["exclude"]),
        "expansions": list(TIMELINE_EXPANSIONS),
        "post.fields": list(POST_FIELDS),
        "user.fields": list(USER_FIELDS),
    }
    token = (st.get("timeline") or {}).get("pagination_token")
    since_id = (st.get("timeline") or {}).get("since_id")
    if paging and token:
        args["pagination_token"] = token
    elif since_id:
        args["since_id"] = str(since_id)
    return args


def search_state(st, name):
    searches = st.setdefault("search", {})
    slot = searches.setdefault(name, {})
    slot.setdefault("pagination_token", None)
    if name == "latest":
        slot.setdefault("since_id", None)
        slot.setdefault("newest_id", None)
        slot.setdefault("sweep_newest_id", None)
    return slot


def search_arguments(st, cfg, name):
    src = cfg["search_sources"][name]
    slot = search_state(st, name)
    args = {
        "query": cfg["search_query"],
        "max_results": src["max_results"],
        "sort_order": src["sort_order"],
    }
    args.update(SEARCH_ARGS)
    if slot.get("pagination_token"):
        args["next_token"] = slot["pagination_token"]
    elif name == "latest" and slot.get("since_id"):
        args["since_id"] = str(slot["since_id"])
    elif name == "top" and int(src.get("lookback_days") or 0) > 0:
        # Full-archive relevancy is dominated by old non-Japanese posts; a recent
        # window makes X search "Top" return the popular recent posts.
        start = now_utc() - timedelta(days=int(src["lookback_days"]))
        args["start_time"] = start.strftime("%Y-%m-%dT%H:%M:%SZ")
    return args


def release_friend_exclusions(posts, seen, cfg):
    """When friend overlap is no longer excluded, let those ids be judged again."""
    if cfg.get("exclude_friend_overlap", False):
        return 0
    freed = [pid for pid, status in seen.items() if status == "excluded:friend" and pid not in posts]
    for pid in freed:
        del seen[pid]
    return freed


def want_timeline(st, run, cfg):
    if run.get("timeline_done"):
        return None
    if int(run.get("pages") or 0) >= cfg["max_pages_per_run"]:
        return None
    token = (st.get("timeline") or {}).get("pagination_token")
    if token:
        return "next"
    return "forward"


def make_plan(st, posts, now, cfg):
    run = st.get("run") or start_run(st, now, cfg)
    rem_day = budget_remaining_today(st, cfg, now)
    cap_min = minute_cap(st, now)
    avail = max(0, min(run["allowance"] - run["used"], cfg["budget"]["max_calls_per_round"], rem_day))
    if cap_min is not None:
        avail = min(avail, cap_min)

    enqueue_from_posts(st, posts)
    desired = []

    def add(kind, tool, args, **extra):
        desired.append(dict(kind=kind, tool=tool, arguments=args, **extra))

    mode = want_timeline(st, run, cfg)
    if mode:
        add("timeline", "get_users_timeline", timeline_arguments(st, cfg, paging=(mode == "next")),
            page=mode)

    run.setdefault("top_done", not cfg["search_sources"]["top"]["enabled"])
    run.setdefault("latest_done", not cfg["search_sources"]["latest"]["enabled"])
    for name in ("top", "latest"):
        src = cfg["search_sources"][name]
        if run.get(name + "_done") or not src["enabled"]:
            run[name + "_done"] = True
            continue
        if int(run.get(name + "_pages") or 0) >= src["max_pages_per_run"]:
            run[name + "_done"] = True
            slot = search_state(st, name)
            slot["pagination_token"] = None
            if name == "latest" and slot.get("sweep_newest_id"):
                slot["since_id"] = slot["sweep_newest_id"]
            continue
        slot = search_state(st, name)
        add(name, "search_posts_all", search_arguments(st, cfg, name),
            sort_order=src["sort_order"],
            page="next" if slot.get("pagination_token") else "first")

    queue = [x for x in (st.get("lookup_queue") or []) if isinstance(x, dict) and x.get("id")]
    if queue and not mode:
        batch = queue[:100]
        ids = [str(x["id"]) for x in batch]
        add("lookup", "get_posts_by_ids", {
            "ids": ids,
            "expansions": list(SEARCH_EXPANSIONS),
            "post.fields": list(POST_FIELDS),
            "user.fields": list(USER_FIELDS),
        }, ids=ids, sources={str(x["id"]): x.get("source") or "lookup" for x in batch})

    crawl_left = max_crawl_calls_per_run(cfg) - int(run.get("account_calls") or 0)
    main_busy = bool(mode) or not run.get("top_done") or not run.get("latest_done") or bool(queue)
    if crawl_enabled(cfg) and crawl_left > 0 and not main_busy:
        active = start_next_batch(st, cfg)
        if active:
            add("account", "search_posts_all", crawl_arguments(active, cfg, SEARCH_ARGS),
                handles=list(active.get("handles") or []),
                query=active.get("query"),
                page="next" if active.get("next_token") else "first")

    info = {"wait_seconds": None, "reason": None, "budget_left_today": rem_day}
    if not desired:
        info["reason"] = "nothing-due"
        calls = []
        if not run.get("timeline_done") and int(run.get("pages") or 0) >= cfg["max_pages_per_run"]:
            run["timeline_done"] = True
        for name in ("top", "latest"):
            if not run.get(name + "_done"):
                run[name + "_done"] = True
    elif avail <= 0 and cap_min == 0 and desired:
        info["wait_seconds"] = 60
        info["reason"] = "minute-budget"
        calls = []
    elif avail <= 0:
        info["reason"] = "budget"
        calls = []
    else:
        calls = desired[:avail]
    for i, c in enumerate(calls):
        c["call_id"] = "C%d" % (i + 1)
    info["done"] = not calls and not info["wait_seconds"]
    return calls, info


def _next_step(calls, info):
    if calls:
        files = " ".join("%s=<file>" % c["call_id"] for c in calls)
        return ("Make every call below with the X MCP tools, copying arguments verbatim. "
                "Then run: python3 bin/ingest.py " + files)
    if info.get("wait_seconds"):
        return "Minute budget is empty. Wait 60 seconds, then run: python3 bin/plan.py"
    return "No X calls. Feed is already rewritten. This run is done."


def print_plan(st, posts, now, cfg=None):
    cfg = cfg or load_config()
    run = st.get("run") or start_run(st, now, cfg)
    calls, info = make_plan(st, posts, now, cfg)
    if info["done"] and not run.get("closed"):
        run["closed"] = True
        st.setdefault("stats", {}).setdefault("runs", [])
        st["stats"]["runs"] = (st["stats"]["runs"] + [{
            "id": run.get("id"),
            "started_at": run.get("started_at"),
            "used": run.get("used", 0),
            "new_posts": run.get("new_posts", 0),
            "by_source": run.get("by_source") or {},
        }])[-48:]
    stored = {}
    for c in calls:
        stored[c["call_id"]] = {k: v for k, v in c.items() if k not in ("arguments",)}
        stored[c["call_id"]]["arguments"] = c["arguments"]
    _atomic_write(PLAN_FILE, json.dumps({
        "run_id": run.get("id"),
        "round": run.get("round", 0) + 1,
        "calls": stored,
    }, ensure_ascii=False, indent=1) + "\n")
    out = {
        "run_id": run.get("id"),
        "round": run.get("round", 0) + 1,
        "calls_this_run": int(run.get("used") or 0),
        "run_allowance": run.get("allowance"),
        "budget_left_today": info["budget_left_today"],
        "done": info["done"],
        "next_step": _next_step(calls, info),
        "calls": [{"call_id": c["call_id"], "tool": c["tool"], "arguments": c["arguments"]} for c in calls],
    }
    if info.get("wait_seconds"):
        out["wait_seconds"] = info["wait_seconds"]
        out["done"] = False
    if info.get("reason"):
        out["reason"] = info["reason"]
    out["new_posts"] = int(run.get("new_posts") or 0)
    out["by_source"] = run.get("by_source") or {}
    print(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    report_calls(run)
    return calls


def main():
    cfg = load_config()
    with Lock():
        st, posts, seen = load_all(cfg)
        now = now_utc()
        budget_roll(st, now)
        cap = None
        if "--max-calls" in sys.argv:
            cap = int(sys.argv[sys.argv.index("--max-calls") + 1])
        new_run = "--new-run" in sys.argv or not st.get("run")
        if new_run:
            sync_friend_index(cfg)
            if not cfg.get("exclude_friend_overlap", False):
                # Keep the takeover feed at or above the friend's count: merge any
                # friend posts we do not have yet (read-only fetch of their JSON).
                try:
                    from friend import fetch_friend_feed
                    from import_friend import merge_friend_feed
                    stats = merge_friend_feed(fetch_friend_feed(cfg.get("friend_feed_url")), st, posts, seen, cfg, now)
                    if stats.get("added"):
                        log("friend merge: %s" % json.dumps(stats, ensure_ascii=False))
                except Exception as exc:  # network failure: continue with what we have
                    log("WARN: friend merge skipped (%s)" % exc)
            freed = release_friend_exclusions(posts, seen, cfg)
            if freed:
                log("released %d ids previously excluded as friend overlap" % len(freed))
            start_run(st, now, cfg, cap)
        calls = print_plan(st, posts, now, cfg)
        save_all(st, posts, seen)
    return 0 if calls is not None else 1


if __name__ == "__main__":
    sys.exit(main())
