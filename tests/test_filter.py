import unittest

from helpers import TempRoot, x_post, x_user


class FilterTests(unittest.TestCase):
    def setUp(self):
        self.root = TempRoot()
        self.root.setup()

    def tearDown(self):
        self.root.cleanup()

    def _handle(self, post, users=None):
        from decide import handle_found_post
        from friend import FriendIndex
        import common
        posts, seen, st = {}, {}, {"excluded_counts": {}}
        action = handle_found_post(
            st, posts, seen, post, users or {"u-alice": x_user()},
            common.now_utc(), common.load_config(), FriendIndex(),
        )
        return action, posts, seen

    def test_keeps_japanese_post_with_gofile_link(self):
        post = x_post("10", "配布します", urls=["https://gofile.io/d/keepme"])
        action, posts, _seen = self._handle(post)
        self.assertEqual(action, "feed")
        self.assertEqual(posts["10"]["text"], "配布します\n\n#gofile")
        self.assertEqual(posts["10"]["gofile_links"], ["https://gofile.io/d/keepme"])

    def test_drops_english_only_post(self):
        post = x_post("11", "here is a file", lang="en", urls=["https://gofile.io/d/english"])
        action, posts, seen = self._handle(post)
        self.assertEqual(action, "excluded")
        self.assertEqual(posts, {})
        self.assertEqual(seen["11"], "excluded:foreign")

    def test_drops_post_without_gofile_url(self):
        post = x_post("12", "日本語だけです #gofile")
        action, posts, seen = self._handle(post)
        self.assertEqual(action, "no-gofile")
        self.assertEqual(posts, {})
        self.assertEqual(seen["12"], "no-gofile")

    def test_drops_plain_retweet(self):
        post = x_post("13", "RT @bob 日本語 https://gofile.io/d/rt")
        post["referenced_posts"] = [{"type": "retweeted", "id": "1"}]
        action, posts, seen = self._handle(post)
        self.assertEqual(action, "repost")
        self.assertEqual(seen["13"], "repost")

    def test_expands_tco_from_entities_without_fetching(self):
        post = x_post("14", "見てね https://t.co/abc", urls=[{
            "url": "https://t.co/abc",
            "expanded_url": "https://gofile.io/d/fromtco",
            "title": "fromtco · Gofile",
        }])
        action, posts, _seen = self._handle(post)
        self.assertEqual(action, "feed")
        self.assertIn("https://gofile.io/d/fromtco", posts["14"]["text_raw"])
        self.assertNotIn("https://", posts["14"]["text"])
        self.assertEqual(posts["14"]["gofile_titles"]["https://gofile.io/d/fromtco"], "fromtco · Gofile")

    def test_same_short_text_with_different_links_is_not_merged(self):
        from decide import handle_found_post
        from friend import FriendIndex
        import common
        posts, seen, st = {}, {}, {"excluded_counts": {}}
        cfg = common.load_config()
        now = common.now_utc()
        friend = FriendIndex()
        low = x_post("21", "配布", impressions=3, urls=["https://gofile.io/d/one"])
        high = x_post("22", "配布", impressions=30, urls=["https://gofile.io/d/two"])
        handle_found_post(st, posts, seen, low, {"u-alice": x_user()}, now, cfg, friend)
        handle_found_post(st, posts, seen, high, {"u-alice": x_user()}, now, cfg, friend)
        self.assertIn("21", posts)
        self.assertIn("22", posts)
        self.assertNotIn("merged_ids", posts["22"])

    def test_same_link_and_same_text_merge_keeps_higher_impressions(self):
        from decide import handle_found_post
        from friend import FriendIndex
        import common
        posts, seen, st = {}, {}, {"excluded_counts": {}}
        cfg = common.load_config()
        now = common.now_utc()
        friend = FriendIndex()
        low = x_post("21", "同じ配布文", impressions=3, urls=["https://gofile.io/d/same"])
        high = x_post("22", "同じ配布文", impressions=30, urls=["https://gofile.io/d/same"])
        handle_found_post(st, posts, seen, low, {"u-alice": x_user()}, now, cfg, friend)
        handle_found_post(st, posts, seen, high, {"u-alice": x_user()}, now, cfg, friend)
        self.assertIn("22", posts)
        self.assertNotIn("21", posts)
        self.assertEqual(posts["22"]["merged_ids"], ["21"])
        self.assertEqual(posts["22"]["impressions"], 30)

    def test_same_gofile_link_with_different_text_stays_separate(self):
        from decide import handle_found_post
        from friend import FriendIndex
        import common
        posts, seen, st = {}, {}, {"excluded_counts": {}}
        cfg = common.load_config()
        now = common.now_utc()
        friend = FriendIndex()
        a = x_post("31", "本文その一", impressions=5, urls=["https://gofile.io/d/shared"])
        b = x_post("32", "本文その二", impressions=50, urls=["https://www.gofile.io/d/shared"])
        handle_found_post(st, posts, seen, a, {"u-alice": x_user()}, now, cfg, friend)
        handle_found_post(st, posts, seen, b, {"u-alice": x_user()}, now, cfg, friend)
        self.assertIn("31", posts)
        self.assertIn("32", posts)

    def _old_internal_gofile_merge(self):
        from decide import handle_found_post
        from friend import FriendIndex
        import common
        posts, seen, st = {}, {}, {"excluded_counts": {}}
        cfg = common.load_config()
        now = common.now_utc()
        friend = FriendIndex()
        a = x_post("31", "本文その一", impressions=5, urls=["https://gofile.io/d/shared"])
        b = x_post("32", "本文その二", impressions=50, urls=["https://www.gofile.io/d/shared"])
        handle_found_post(st, posts, seen, a, {"u-alice": x_user()}, now, cfg, friend)
        handle_found_post(st, posts, seen, b, {"u-alice": x_user()}, now, cfg, friend)
        self.assertIn("32", posts)
        self.assertNotIn("31", posts)
        self.assertIn("31", posts["32"]["merged_ids"])

    def test_minor_term_is_excluded(self):
        post = x_post("40", "学校の配布", urls=["https://gofile.io/d/nope"])
        action, posts, seen = self._handle(post)
        self.assertEqual(action, "excluded")
        self.assertEqual(seen["40"], "excluded:minor")
        self.assertEqual(posts, {})


if __name__ == "__main__":
    unittest.main()
