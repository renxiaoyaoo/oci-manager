import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


TEST_DB = Path(tempfile.gettempdir()) / "oci-manager-tests.db"
os.environ["APP_DATABASE_PATH"] = str(TEST_DB)
os.environ["APP_API_TOKEN"] = "test-token-longer-than-sixteen"

from app.database import initialize  # noqa: E402
from app import services  # noqa: E402


CONNECTION = {
    "tenancy_id": "ocid1.tenancy.test",
    "tenancy_name": "Test tenancy",
    "home_region": "ap-test-1",
    "regions": ["ap-test-1"],
    "user_id": "ocid1.user.test",
    "fingerprint": "00:11",
}


def scan_item(source):
    return {
        "category": "network_security",
        "resource_type": "security_list",
        "resource_key": "ap-test-1:/:vcn:main:security-list:default",
        "normalized": {"ingress_security_rules": [{"source": source}], "egress_security_rules": []},
        "source_ref": {"region": "ap-test-1", "resource_id": source},
        "sync_supported": True,
    }


class ServiceTests(unittest.TestCase):
    def setUp(self):
        TEST_DB.unlink(missing_ok=True)
        initialize()

    @patch("app.services.oci_service.connection_test", return_value=CONNECTION)
    def test_first_import_becomes_default_and_next_can_replace_it(self, _):
        first = services.import_account("DEFAULT", None)
        second = services.import_account("SECOND", "Second")
        self.assertTrue(first["is_default"])
        self.assertFalse(second["is_default"])
        updated = services.update_account(second["id"], None, None, True)
        accounts = services.list_accounts()
        self.assertTrue(updated["is_default"])
        self.assertEqual(sum(1 for account in accounts if account["is_default"]), 1)

    @patch("app.services.oci_service.scan_profile")
    @patch("app.services.oci_service.connection_test", return_value=CONNECTION)
    def test_scans_produce_default_relative_difference(self, _, scan_profile):
        first = services.import_account("DEFAULT", "Default")
        second = services.import_account("SECOND", "Second")
        scan_profile.side_effect = [
            ([scan_item("10.0.0.0/24")], {"network_security": {"status": "ok", "count": 1}}),
            ([scan_item("0.0.0.0/0")], {"network_security": {"status": "ok", "count": 1}}),
        ]
        progress = []
        services.scan_accounts([first["id"], second["id"]], progress=progress.append)
        self.assertEqual(len(progress), 2)
        differences = services.differences(second["id"])
        self.assertEqual(len(differences), 1)
        self.assertTrue(differences[0]["sync_supported"])
        preview = services.create_preview([differences[0]["id"]])
        self.assertEqual(preview["target_account_id"], second["id"])

        with self.assertRaises(services.AppError) as context:
            services.start_scan_run()
        self.assertEqual(context.exception.code, "SCAN_COOLDOWN")


if __name__ == "__main__":
    unittest.main()
