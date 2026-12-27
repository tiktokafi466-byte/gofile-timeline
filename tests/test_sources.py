"""Top / Latest search planning, ingest, and friend import."""
import json
import os
import unittest

from helpers import TempRoot, timeline_payload, write_json, x_post, x_user


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.root = TempRoot()
        self.path = self.root.setup()

    def tearDown(self):
        self.root.cleanup()

    def test_new_run_plans_timeline_top_and_latest(self):
        import common
        import plan
        cfg = common.load_config()
        st, posts, seen = common.load_all(cfg)
        now = common.now_utc()
        plan.start_run(st, now, cfg)
        calls, _ = plan.make_plan(st, posts, now, cfg)
        by_kind = {c["kind"]: c for c in calls}
        self.assertEqual(set(by_kind), {"timeline", "top", "latest"})
        top = by_kind["top"]["arguments"]
        latest = by_kind["latest"]["arguments"]
        self.assertEqual(by_kind["top"]["tool"], "search_posts_all")
        self.assertEqual(by_kind["latest"]["tool"], "search_posts_all")
        self.assertEqual(top["sort_order"], "relevancy")
        self.assertEqual(latest["sort_order"], "recency")
        for args in (top, latest):
            self.assertEqual(args["query"], '(url:gofile.io OR "gofile.io/d") -is:retweet')
            self.assertIn("post.fields", args)
            self.assertIn("user.fields", args)
            self.assertIn("expansions", args)
            self.assertNotIn("next_token", args)

    def test_search_pages_then_account_crawl(self):
        import common
        import ingest
        import plan
        from friend import FriendIndex
        cfg = common.load_config()
        st, posts, seen = common.load_all(cfg)
        posts["1"] = {"id": "1", "handle": "alice", "qualified": True, "gofile_links": ["https://gofile.io/d/x"]}
        now = common.now_utc()
        run = plan.start_run(st, now, cfg)
        run["timeline_done"] = True
        page = timeline_payload([x_post("901", "話題の配布です", urls=["https://gofile.io/d/top1"])], [x_user()], next_token="TOPNEXT")
        ingest.absorb_search(st, posts, seen, page, now, cfg, {"kind": "top"}, run, FriendIndex())
        self.assertFalse(run["top_done"])
        calls, _ = plan.make_plan(st, posts, now, cfg)
        top = [c for c in calls if c["kind"] == "top"][0]
        self.assertEqual(top["arguments"]["next_token"], "TOPNEXT")
        last = timeline_payload([x_post("902", "最新の配布です", urls=["https://gofile.io/d/lat1"])], [x_user()])
        ingest.absorb_search(st, posts, seen, last, now, cfg, {"kind": "latest"}, run, FriendIndex())
        self.assertTrue(run["latest_done"])
        self.assertEqual(st["search"]["latest"]["since_id"], "902")
        ingest.absorb_search(st, posts, seen, timeline_payload([], [x_user()]), now, cfg, {"kind": "top"}, run, FriendIndex())
        self.assertTrue(run["top_done"])
        self.assertIn("901", posts)
        self.assertIn("902", posts)
        calls, _ = plan.make_plan(st, posts, now, cfg)
        self.assertEqual([c["kind"] for c in calls], ["account"])
        run2 = plan.start_run(st, now, cfg)
        calls, _ = plan.make_plan(st, posts, now, cfg)
        latest = [c for c in calls if c["kind"] == "latest"][0]
        self.assertEqual(latest["arguments"]["since_id"], "902")

    def test_friend_import_keeps_existing_and_skips_safety(self):
        import common
        from import_friend import merge_friend_feed
        cfg = common.load_config()
        st, posts, seen = common.load_all(cfg)
        posts["5"] = {"id": "5", "handle": "alice", "qualified": True, "text_raw": "既存", "gofile_links": ["https://gofile.io/d/mine"]}
        feed = {"posts": [
            {"id": "11", "handle": "bob", "name": "Bob", "url": "https://x.com/bob/status/11", "posted_at": "2026-12-20T10:00:00+09:00",
             "lang": "ja", "text_raw": "配布 https://gofile.io/d/f1", "gofile_links": ["https://gofile.io/d/f1"], "gone": False},
            {"id": "12", "handle": "bob", "name": "Bob", "url": "https://x.com/bob/status/12", "posted_at": "2026-12-20T11:00:00+09:00",
             "lang": "ja", "text_raw": "配布 https://gofile.io/d/f2", "gofile_links": ["https://gofile.io/d/f2"], "gone": False},
            {"id": "13", "handle": "bob", "name": "Bob", "url": "https://x.com/bob/status/13", "posted_at": "2026-12-20T12:00:00+09:00",
             "lang": "ja", "text_raw": "学校の配布 https://gofile.io/d/f3", "gofile_links": ["https://gofile.io/d/f3"], "gone": False},
        ]}
        stats = merge_friend_feed(feed, st, posts, seen, cfg)
        self.assertEqual(stats["added"], 2)
        self.assertEqual(stats["safety_excluded"], 1)
        self.assertIn("5", posts)
        self.assertIn("11", posts)
        self.assertIn("12", posts)
        self.assertNotIn("13", posts)
        again = merge_friend_feed(feed, st, posts, seen, cfg)
        self.assertEqual(again["added"], 0)


if __name__ == "__main__":
    unittest.main()
