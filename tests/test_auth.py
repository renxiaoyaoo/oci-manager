import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


os.environ.setdefault("APP_API_TOKEN", "test-token-longer-than-sixteen")
os.environ.setdefault(
    "APP_DATABASE_PATH", str(Path(tempfile.gettempdir()) / "oci-manager-tests.db")
)

from app import main, services  # noqa: E402


class AuthenticationTests(unittest.TestCase):
    def test_cloudflare_access_requires_authenticated_user_header(self):
        configured = SimpleNamespace(auth_mode="cloudflare_access", api_token="")
        with patch.object(main, "settings", configured):
            with self.assertRaises(services.AppError) as context:
                main.require_auth()
            self.assertEqual(context.exception.status_code, 401)

    def test_cloudflare_access_accepts_authenticated_user_header(self):
        configured = SimpleNamespace(auth_mode="cloudflare_access", api_token="")
        with patch.object(main, "settings", configured):
            self.assertIsNone(
                main.require_auth(cf_access_authenticated_user_email="user@example.com")
            )

    def test_token_mode_still_accepts_configured_bearer_token(self):
        configured = SimpleNamespace(auth_mode="token", api_token="test-token-longer-than-sixteen")
        with patch.object(main, "settings", configured):
            self.assertIsNone(main.require_auth(authorization="Bearer test-token-longer-than-sixteen"))


if __name__ == "__main__":
    unittest.main()
