from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import resource_discovery


class ResourceDiscoveryTests(unittest.TestCase):
    def test_parses_resources_and_redacts_account_specific_ocids(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "core.tf"
            path.write_text(
                '''
resource "oci_core_vcn" "export_main" {
  compartment_id = "ocid1.compartment.oc1..privatevalue"
  display_name   = "main"
  cidr_blocks    = ["10.0.1.0/24", "10.0.0.0/24"]
  time_created   = "2026-01-01T00:00:00Z"
}
''',
                encoding="utf-8",
            )
            items = resource_discovery.parse_directory(
                Path(directory),
                scope_key="home:/",
                region="us-example-1",
                compartment_path="/",
            )

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["resource_key"], "home:/:oci_core_vcn:main")
        self.assertEqual(items[0]["normalized"]["compartment_id"], "<ocid:compartment>")
        self.assertEqual(
            items[0]["normalized"]["cidr_blocks"], ["10.0.0.0/24", "10.0.1.0/24"]
        )
        self.assertNotIn("time_created", items[0]["normalized"])

    def test_skips_resources_with_existing_safe_sync_adapter(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "core.tf").write_text(
                '''
resource "oci_core_security_list" "export_default" {
  display_name = "Default Security List"
}
''',
                encoding="utf-8",
            )
            items = resource_discovery.parse_directory(
                Path(directory),
                scope_key="home:/",
                region="us-example-1",
                compartment_path="/",
            )
        self.assertEqual(items, [])

    def test_skips_oracle_vendor_software_sources_but_keeps_custom_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "osmh.tf").write_text(
                '''
resource "oci_os_management_hub_software_source" "export_vendor" {
  display_name         = "Oracle Linux 9 BaseOS"
  software_source_type = "VENDOR"
}
resource "oci_os_management_hub_software_source" "export_custom" {
  display_name         = "Home packages"
  software_source_type = "CUSTOM"
}
''',
                encoding="utf-8",
            )
            items = resource_discovery.parse_directory(
                Path(directory),
                scope_key="home:/",
                region="us-example-1",
                compartment_path="/",
            )
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["resource_key"], "home:/:oci_os_management_hub_software_source:custom")

    @patch("app.resource_discovery.time.sleep")
    @patch("app.resource_discovery._export_scope")
    @patch("app.resource_discovery.supported_services")
    def test_scans_tenancy_and_every_region_compartment_pair(self, services, export, sleep):
        services.return_value = [
            {"name": "identity", "scope": "tenancy"},
            {"name": "core", "scope": "compartment"},
        ]
        export.return_value = ([], {"status": "ok", "scope": "test", "count": 0})

        _, status = resource_discovery.discover_profile(
            {"region": "us-home-1"},
            ["us-home-1", "eu-other-1"],
            {"root": "/", "child": "/child"},
        )

        self.assertEqual(export.call_count, 5)
        self.assertEqual(sleep.call_count, 4)
        self.assertEqual(status["supported_services"], 2)
        self.assertEqual(status["scopes"], 5)


if __name__ == "__main__":
    unittest.main()
