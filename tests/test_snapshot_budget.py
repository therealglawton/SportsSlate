import unittest

from services.snapshots import SnapshotCache, _payload_size


class SnapshotBudgetTests(unittest.TestCase):
    def test_byte_limit_evicts_least_recent_and_accounts_for_refresh(self):
        data = {"events": ["x" * 1000]}
        size = _payload_size(data)
        cache = SnapshotCache(max_bytes=size * 2)
        for key in ("a", "b", "a", "c"):
            cache.get((key,), lambda: data, 60)
        self.assertEqual(list(cache.entries), [("a",), ("c",)])
        self.assertEqual(cache.used_bytes, size * 2)
        cache.get(("a",), lambda: {}, 0)
        self.assertEqual(cache.used_bytes, size + _payload_size({}))

    def test_oversized_response_is_served_without_displacing_other_keys(self):
        cache = SnapshotCache(max_bytes=512)
        cache.get(("small",), dict, 60)
        large = {"events": ["x" * 1000]}
        self.assertIs(cache.get(("big",), lambda: large, 60).data, large)
        self.assertEqual(list(cache.entries), [("small",)])
