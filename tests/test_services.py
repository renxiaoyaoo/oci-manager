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


if __name__ == "__main__":
    unittest.main()
