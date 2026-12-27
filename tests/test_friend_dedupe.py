import os
import unittest
from unittest import mock

from helpers import TempRoot, timeline_payload, x_post, x_user


class FriendDedupeTests(unittest.TestCase):
    def setUp(self):
        self.root = TempRoot()

    def tearDown(self):
        self.root.cleanup()

    def _index(self, **kwargs):
        base = {
            "fetched_at": "2026-12-26T00:00:00+09:00",
            "source_url": "https://example.test/friend.json",
            "post_count": 1,
            "ids": [],
            "gofile_links": [],
            "texts": [],
        }
        base.update(kwargs)
        return base

    def test_index_collects_ids_merged_ids_links_and_text(self):
        self.root.setup()
        from friend import index_from_feed
        from textutil import gofile_key, normalize_text
        feed = {
            "posts": [{
                "id": "100",
                "merged_ids": ["101", "102"],
                "gofile_links": ["https://www.gofile.io/d/AbC123/"],
                "text": "こんにちは\n\n#gofile",
                "text_raw": "こんにちは https://gofile.io/d/AbC123",
            }]
        }
        index = index_from_feed(feed, "https://example.test/friend.json", "2026-12-26T01:00:00+09:00")
        self.assertEqual(index["ids"], ["100", "101", "102"])
        self.assertIn(gofile_key("https://gofile.io/d/abc123"), index["gofile_links"])
        self.assertIn(normalize_text("こんにちは"), index["texts"])

    def test_exclude_by_id(self):
        self.root.setup(config={"exclude_friend_overlap": True}, friend_index=self._index(ids=["200"]))
        from decide import handle_found_post
        from friend import FriendIndex, load_friend_index
        posts, seen, st = {}, {}, {"excluded_counts": {}}
        friend = FriendIndex(load_friend_index())
        post = x_post("200", "日本語です", urls=["https://gofile.io/d/zzz"])
        action = handle_found_post(st, posts, seen, post, {"u-alice": x_user()}, __import__("common").now_utc(), __import__("common").load_config(), friend)
        self.assertEqual(action, "excluded")
        self.assertEqual(posts, {})
        self.assertTrue(str(seen["200"]).startswith("excluded:friend"))

    def test_exclude_by_merged_id(self):
        self.root.setup(config={"exclude_friend_overlap": True}, friend_index=self._index(ids=["301"]))
        from decide import handle_found_post
        from friend import FriendIndex, load_friend_index
        posts, seen, st = {}, {}, {"excluded_counts": {}}
        friend = FriendIndex(load_friend_index())
        post = x_post("301", "別の日本語", urls=["https://gofile.io/d/other"])
        action = handle_found_post(st, posts, seen, post, {"u-alice": x_user()}, __import__("common").now_utc(), __import__("common").load_config(), friend)
        self.assertEqual(action, "excluded")
        self.assertEqual(posts, {})

    def test_exclude_by_gofile_url(self):
        from textutil import gofile_key
        self.root.setup(config={"exclude_friend_overlap": True}, friend_index=self._index(gofile_links=[gofile_key("https://gofile.io/d/SameLink")]))
        from decide import handle_found_post
        from friend import FriendIndex, load_friend_index
        posts, seen, st = {}, {}, {"excluded_counts": {}}
        friend = FriendIndex(load_friend_index())
        post = x_post("400", "新しい日本語の本文", urls=["https://WWW.gofile.io/d/SameLink/"])
        action = handle_found_post(st, posts, seen, post, {"u-alice": x_user()}, __import__("common").now_utc(), __import__("common").load_config(), friend)
        self.assertEqual(action, "excluded")
        self.assertEqual(posts, {})

    def test_exclude_by_normalized_text(self):
        from textutil import normalize_text
        self.root.setup(config={"exclude_friend_overlap": True}, friend_index=self._index(texts=[normalize_text("同じ本文です")]))
        from decide import handle_found_post
        from friend import FriendIndex, load_friend_index
        posts, seen, st = {}, {}, {"excluded_counts": {}}
        friend = FriendIndex(load_friend_index())
        post = x_post("500", "同じ本文です https://gofile.io/d/unique1", urls=["https://gofile.io/d/unique1"])
        action = handle_found_post(st, posts, seen, post, {"u-alice": x_user()}, __import__("common").now_utc(), __import__("common").load_config(), friend)
        self.assertEqual(action, "excluded")
        self.assertEqual(posts, {})

    def test_keeps_non_overlapping_japanese_gofile_post(self):
        self.root.setup(config={"exclude_friend_overlap": True}, friend_index=self._index(ids=["1"], gofile_links=["gofile.io/d/old"], texts=["古い本文"]))
        from decide import handle_found_post
        from friend import FriendIndex, load_friend_index
        posts, seen, st = {}, {}, {"excluded_counts": {}}
        friend = FriendIndex(load_friend_index())
        post = x_post("600", "新しい配布です", urls=[{"expanded_url": "https://gofile.io/d/newone", "title": "folder · Gofile"}])
        action = handle_found_post(st, posts, seen, post, {"u-alice": x_user()}, __import__("common").now_utc(), __import__("common").load_config(), friend)
        self.assertEqual(action, "feed")
        self.assertIn("600", posts)
        self.assertEqual(posts["600"]["gofile_titles"]["https://gofile.io/d/newone"], "folder · Gofile")

    def test_fetch_failure_falls_back_to_cache(self):
        cached = self._index(ids=["9"], gofile_links=["gofile.io/d/cached"], texts=["cached text"])
        self.root.setup(config={"exclude_friend_overlap": True}, friend_index=cached)
        from friend import load_friend_index, sync_friend_index
        import common

        def boom(url):
            raise OSError("temporary failure")

        index, fallback = sync_friend_index(common.load_config(), fetch=boom)
        self.assertTrue(fallback)
        self.assertEqual(index["ids"], ["9"])
        self.assertEqual(load_friend_index()["ids"], ["9"])

    def test_successful_fetch_rewrites_cache(self):
        self.root.setup()
        from friend import load_friend_index, sync_friend_index
        import common

        def fake(url):
            return {"posts": [{"id": "77", "merged_ids": ["78"], "gofile_links": ["https://gofile.io/d/Zz"], "text": "本文A\n\n#gofile"}]}

        index, fallback = sync_friend_index(common.load_config(), fetch=fake)
        self.assertFalse(fallback)
        self.assertEqual(sorted(index["ids"]), ["77", "78"])
        self.assertEqual(load_friend_index()["ids"], index["ids"])

    def test_overlap_is_kept_when_friend_exclusion_is_off(self):
        self.root.setup(friend_index=self._index(ids=["700"]))
        from decide import handle_found_post
        from friend import FriendIndex, load_friend_index
        import common
        self.assertFalse(common.load_config()["exclude_friend_overlap"])
        posts, seen, st = {}, {}, {"excluded_counts": {}}
        friend = FriendIndex(load_friend_index())
        post = x_post("700", "日本語です", urls=["https://gofile.io/d/zzz"])
        action = handle_found_post(st, posts, seen, post, {"u-alice": x_user()}, common.now_utc(), common.load_config(), friend)
        self.assertEqual(action, "feed")
        self.assertIn("700", posts)


if __name__ == "__main__":
    unittest.main()
