import json
import os
import unittest

from helpers import TempRoot, write_json


def sample_post(**kwargs):
    post = {
        "id": "1000",
        "url": "https://x.com/alice/status/1000",
        "handle": "alice",
        "name": "Alice",
        "posted_at": "2026-12-25T21:00:00+09:00",
        "lang": "ja",
        "impressions": 10,
        "likes": 1,
        "reposts": 0,
        "replies": 0,
        "quotes": 0,
        "bookmarks": 0,
        "counted_at": "2026-12-25T21:05:00+09:00",
        "gofile_links": ["https://gofile.io/d/abc"],
        "text_raw": "本文です https://gofile.io/d/abc",
        "text": "本文です\n\n#gofile",
        "gone": False,
    }
    post.update(kwargs)
    return post


class ValidateTests(unittest.TestCase):
    def setUp(self):
        self.root = TempRoot()

    def tearDown(self):
        self.root.cleanup()

    def _write_feed(self, posts):
        path = self.root.path
        feed = {
            "generated_at": "2026-12-26T00:54:53+09:00",
            "count": len(posts),
            "posts": posts,
        }
        with open(os.path.join(path, "data", "gofile-feed.json"), "w", encoding="utf-8") as f:
            json.dump(feed, f, ensure_ascii=False)
            f.write("\n")

    def test_empty_feed_is_valid(self):
        self.root.setup()
        import validate
        self.assertEqual(validate.main(), 0)

    def test_valid_post_passes(self):
        self.root.setup()
        self._write_feed([sample_post()])
        import validate
        self.assertEqual(validate.main(), 0)

    def test_count_mismatch_fails(self):
        self.root.setup()
        path = os.path.join(self.root.path, "data", "gofile-feed.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"generated_at": "2026-12-26T00:54:53+09:00", "count": 2, "posts": []}, f)
        import validate
        self.assertEqual(validate.main(), 1)

    def test_friend_id_overlap_fails(self):
        self.root.setup(config={"exclude_friend_overlap": True}, friend_index={
            "fetched_at": "2026-12-26T00:00:00+09:00",
            "source_url": "https://example.test/friend.json",
            "post_count": 1,
            "ids": ["1000"],
            "gofile_links": [],
            "texts": [],
        })
        self._write_feed([sample_post()])
        import validate
        self.assertEqual(validate.main(), 1)

    def test_friend_gofile_overlap_fails(self):
        from textutil import gofile_key
        self.root.setup(config={"exclude_friend_overlap": True}, friend_index={
            "fetched_at": "2026-12-26T00:00:00+09:00",
            "source_url": "https://example.test/friend.json",
            "post_count": 1,
            "ids": [],
            "gofile_links": [gofile_key("https://gofile.io/d/abc")],
            "texts": [],
        })
        self._write_feed([sample_post()])
        import validate
        self.assertEqual(validate.main(), 1)

    def test_friend_text_overlap_fails(self):
        from textutil import normalize_text
        self.root.setup(config={"exclude_friend_overlap": True}, friend_index={
            "fetched_at": "2026-12-26T00:00:00+09:00",
            "source_url": "https://example.test/friend.json",
            "post_count": 1,
            "ids": [],
            "gofile_links": [],
            "texts": [normalize_text("本文です")],
        })
        self._write_feed([sample_post()])
        import validate
        self.assertEqual(validate.main(), 1)

    def test_friend_merged_id_overlap_fails(self):
        self.root.setup(config={"exclude_friend_overlap": True}, friend_index={
            "fetched_at": "2026-12-26T00:00:00+09:00",
            "source_url": "https://example.test/friend.json",
            "post_count": 1,
            "ids": ["1001"],
            "gofile_links": [],
            "texts": [],
        })
        self._write_feed([sample_post(merged_ids=["1001"])])
        import validate
        self.assertEqual(validate.main(), 1)

    def test_bad_timestamp_fails(self):
        self.root.setup()
        self._write_feed([sample_post(posted_at="2026-12-25T21:00:00Z")])
        import validate
        self.assertEqual(validate.main(), 1)

    def test_friend_overlap_allowed_and_floor_enforced_by_default(self):
        self.root.setup(friend_index={
            "fetched_at": "2026-12-26T00:00:00+09:00",
            "source_url": "https://example.test/friend.json",
            "post_count": 1,
            "ids": ["1000"],
            "gofile_links": [],
            "texts": [],
        })
        self._write_feed([sample_post()])
        import validate
        self.assertEqual(validate.main(), 0)
        self._write_feed([])
        self.assertEqual(validate.main(), 1)

    def test_same_link_different_text_is_valid(self):
        self.root.setup()
        self._write_feed([
            sample_post(),
            sample_post(id="1002", url="https://x.com/alice/status/1002", text_raw="別の本文 https://gofile.io/d/abc", text="別の本文\n\n#gofile",
                        posted_at="2026-12-25T20:00:00+09:00"),
        ])
        import validate
        self.assertEqual(validate.main(), 0)


if __name__ == "__main__":
    unittest.main()
