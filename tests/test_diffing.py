import unittest

from app.diffing import compare_items


def item(value, *, sync=True):
    return {
        "category": "network_security",
        "resource_type": "security_list",
        "resource_key": "region:/:vcn:main:security-list:default",
        "normalized": value,
        "source_ref": {"resource_id": "ignored"},
        "sync_supported": sync,
    }


class CompareItemsTests(unittest.TestCase):
    def test_equal_normalized_values_do_not_create_difference(self):
        values = {"ingress_security_rules": [], "egress_security_rules": []}
        result = compare_items("base", "target", "account", [item(values)], [item(values)])
        self.assertEqual(result, [])

    def test_existing_security_list_change_is_syncable(self):
        result = compare_items(
            "base",
            "target",
            "account",
            [item({"ingress_security_rules": [{"source": "10.0.0.0/24"}]})],
            [item({"ingress_security_rules": [{"source": "0.0.0.0/0"}]})],
        )
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["change_type"], "changed")
        self.assertTrue(result[0]["sync_supported"])

    def test_missing_target_resource_is_read_only(self):
        result = compare_items("base", "target", "account", [item({"x": 1})], [])
        self.assertEqual(result[0]["change_type"], "missing")
        self.assertFalse(result[0]["sync_supported"])


if __name__ == "__main__":
    unittest.main()

