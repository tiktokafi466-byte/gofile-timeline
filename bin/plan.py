#!/usr/bin/env python3
"""Print the X calls for this round as one JSON object on stdout.

  bin/plan.py --new-run
  bin/plan.py --new-run --max-calls N

The scripts never call X. An agent runs the printed calls with the X MCP tools
and passes the result files to bin/ingest.py.

Primary source is get_users_timeline for the configured user. since_id and
pagination_token live in state/state.json so a run can resume without missing
pages. Optional account-history crawl uses search_posts_all after the timeline
pages for this run are done.
"""
import json
import sys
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

    crawl_left = max_crawl_calls_per_run(cfg) - int(run.get("account_calls") or 0)
    timeline_busy = bool(mode)
    if crawl_enabled(cfg) and crawl_left > 0 and not timeline_busy:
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
            start_run(st, now, cfg, cap)
        calls = print_plan(st, posts, now, cfg)
        save_all(st, posts, seen)
    return 0 if calls is not None else 1


if __name__ == "__main__":
    sys.exit(main())
