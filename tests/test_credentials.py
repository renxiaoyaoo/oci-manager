import io
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app import oci_service


CONFIG = """[DEFAULT]
user=ocid1.user.oc1..example
fingerprint=aa:bb:cc:dd:ee:ff:00:11:22:33:44:55:66:77:88:99
tenancy=ocid1.tenancy.oc1..example
region=ap-tokyo-1
key_file=/Users/example/.oci/key.pem
"""


class CredentialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.private_key = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode("utf-8")

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.mount = Path(self.temporary.name)
        self.settings = SimpleNamespace(
            oci_mount_path=self.mount,
            oci_config_path=self.mount / "config",
        )
        self.settings_patch = patch("app.oci_service.settings", self.settings)
        self.settings_patch.start()

    def tearDown(self):
        self.settings_patch.stop()
        self.temporary.cleanup()

    def test_profile_is_saved_with_restrictive_permissions_and_can_be_exported(self):
        oci_service.save_managed_profile("DEFAULT", CONFIG, self.private_key)

        key_path = self.mount / "keys" / "DEFAULT.pem"
        self.assertEqual(stat.S_IMODE(key_path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.settings.oci_config_path.stat().st_mode), 0o600)
        self.assertNotIn("BEGIN PRIVATE KEY", self.settings.oci_config_path.read_text())

        bundle = oci_service.export_profile_bundle("DEFAULT")
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            self.assertEqual(set(archive.namelist()), {"config", "DEFAULT.pem"})
            self.assertIn(b"key_file=./DEFAULT.pem", archive.read("config"))
            self.assertEqual(archive.read("DEFAULT.pem"), self.private_key.encode("utf-8"))

    def test_invalid_private_key_is_not_saved(self):
        with self.assertRaises(oci_service.OciOperationError) as context:
            oci_service.save_managed_profile("DEFAULT", CONFIG, "not a pem")
        self.assertEqual(context.exception.code, "OCI_KEY_INVALID")
        self.assertFalse(self.settings.oci_config_path.exists())

    def test_rollback_removes_new_credentials(self):
        receipt = oci_service.save_managed_profile("DEFAULT", CONFIG, self.private_key)
        oci_service.rollback_managed_profile(receipt)
        self.assertFalse(self.settings.oci_config_path.exists())
        self.assertFalse(receipt.key_path.exists())

    def test_multiple_profiles_export_as_one_bundle(self):
        oci_service.save_managed_profile("DEFAULT", CONFIG, self.private_key)
        oci_service.save_managed_profile("SECOND", CONFIG, self.private_key)

        bundle = oci_service.export_profiles_bundle(["DEFAULT", "SECOND"])
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            self.assertEqual(
                set(archive.namelist()),
                {
                    "DEFAULT/config",
                    "DEFAULT/DEFAULT.pem",
                    "SECOND/config",
                    "SECOND/SECOND.pem",
                },
            )

    def test_single_home_vcn_has_cross_account_match_key(self):
        first = oci_service._vcn_resource_key(
            "us-sanjose-1", "us-sanjose-1", "/", "vcn-one", 1
        )
        second = oci_service._vcn_resource_key(
            "ap-singapore-1", "ap-singapore-1", "/", "vcn-two", 1
        )
        self.assertEqual(first, "home:/:vcn:single")
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
