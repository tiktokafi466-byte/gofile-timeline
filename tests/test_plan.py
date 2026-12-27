import json
import os
import unittest

from helpers import TempRoot, timeline_payload, x_post, x_user
from datetime import datetime, timedelta, timezone


def recent_utc():
    return (datetime.now(timezone.utc) - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.root = TempRoot()
        self.path = self.root.setup()

    def tearDown(self):
        self.root.cleanup()

    def test_first_plan_asks_for_home_timeline(self):
        import common
        import plan
        cfg = common.load_config()
        st, posts, seen = common.load_all(cfg)
        now = common.now_utc()
        plan.start_run(st, now, cfg)
        calls, info = plan.make_plan(st, posts, now, cfg)
        self.assertEqual([c["kind"] for c in calls], ["timeline", "top", "latest"])
        call = calls[0]
        self.assertEqual(call["tool"], "get_users_timeline")
        args = call["arguments"]
        self.assertEqual(args["id"], "2136489551401242624")
        self.assertEqual(args["max_results"], 100)
        self.assertEqual(args["exclude"], ["retweets"])
        self.assertEqual(args["expansions"], ["author_id", "referenced_posts"])
        self.assertEqual(args["post.fields"], ["created_at", "entities", "lang", "note_post", "public_metrics", "text"])
        self.assertEqual(args["user.fields"], ["name", "username"])
        self.assertNotIn("pagination_token", args)
        self.assertNotIn("since_id", args)
        self.assertFalse(info["done"])

    def test_pagination_token_is_reused(self):
        import common
        import plan
        cfg = common.load_config()
        st, posts, seen = common.load_all(cfg)
        st["timeline"]["pagination_token"] = "PAGE2TOKEN"
        now = common.now_utc()
        plan.start_run(st, now, cfg)
        calls, info = plan.make_plan(st, posts, now, cfg)
        self.assertEqual(calls[0]["arguments"]["pagination_token"], "PAGE2TOKEN")
        self.assertNotIn("since_id", calls[0]["arguments"])

    def test_since_id_is_sent_when_no_page_token(self):
        import common
        import plan
        cfg = common.load_config()
        st, posts, seen = common.load_all(cfg)
        st["timeline"]["since_id"] = "12345"
        now = common.now_utc()
        plan.start_run(st, now, cfg)
        calls, _info = plan.make_plan(st, posts, now, cfg)
        self.assertEqual(calls[0]["arguments"]["since_id"], "12345")
        self.assertNotIn("pagination_token", calls[0]["arguments"])

    def test_ingest_saves_next_token_then_clears_it(self):
        import common
        import ingest
        import plan
        from friend import FriendIndex
        cfg = common.load_config()
        st, posts, seen = common.load_all(cfg)
        now = common.now_utc()
        run = plan.start_run(st, now, cfg)
        friend = FriendIndex()
        page1 = timeline_payload(
            [x_post("900", "日本語の投稿", urls=["https://gofile.io/d/aaa"], created=recent_utc())],
            [x_user()],
            next_token="NEXTPAGE",
        )
        ingest.absorb_timeline(st, posts, seen, page1, now, cfg, {"kind": "timeline"}, run, friend)
        self.assertEqual(st["timeline"]["pagination_token"], "NEXTPAGE")
        self.assertFalse(run["timeline_done"])
        self.assertEqual(st["timeline"]["newest_id"], "900")
        page2 = timeline_payload(
            [x_post("800", "二つ目の日本語", urls=["https://gofile.io/d/bbb"], created=recent_utc())],
            [x_user()],
        )
        ingest.absorb_timeline(st, posts, seen, page2, now, cfg, {"kind": "timeline"}, run, friend)
        self.assertIsNone(st["timeline"]["pagination_token"])
        self.assertTrue(run["timeline_done"])
        self.assertEqual(st["timeline"]["since_id"], "900")

    def test_account_crawl_waits_until_timeline_is_done(self):
        import common
        import plan
        cfg = common.load_config()
        st, posts, seen = common.load_all(cfg)
        posts["1"] = {
            "id": "1", "handle": "alice", "qualified": True, "gofile_links": ["https://gofile.io/d/x"],
        }
        now = common.now_utc()
        run = plan.start_run(st, now, cfg)
        calls, _ = plan.make_plan(st, posts, now, cfg)
        self.assertEqual(calls[0]["tool"], "get_users_timeline")
        run["timeline_done"] = True
        run["top_done"] = True
        run["latest_done"] = True
        calls, _ = plan.make_plan(st, posts, now, cfg)
        self.assertEqual(calls[0]["tool"], "search_posts_all")
        self.assertEqual(calls[0]["kind"], "account")
        self.assertIn("from:alice", calls[0]["arguments"]["query"])
        self.assertIn("gofile.io", calls[0]["arguments"]["query"])


if __name__ == "__main__":
    unittest.main()
