"""Verify only the explicit private, provider-disabled release drill can start."""
import base64
import os
from pathlib import Path
import secrets
import subprocess
import sys

from django.test import SimpleTestCase


class Stage10ReleaseProfile(SimpleTestCase):
    def test_safe_profile_loads_and_invalid_configuration_is_refused(self):
        workspace = Path(__file__).resolve().parents[1]
        baseline = {
            "DJANGO_ALLOWED_HOSTS": "api,staging.finora.test",
            "CSRF_TRUSTED_ORIGINS": "https://staging.finora.test",
            "FRONTEND_ORIGIN": "https://staging.finora.test",
            "POSTGRES_DB": "finora_synthetic",
            "POSTGRES_USER": "finora",
            "POSTGRES_HOST": "db",
            "POSTGRES_PASSWORD": secrets.token_hex(24),
            "DJANGO_SECRET_KEY": secrets.token_hex(40),
            "REDIS_URL": "redis://redis:6379/0",
            "FINORA_RELEASE_DRILL": "1",
            "FINORA_STATEMENT_ACCESS": secrets.token_hex(15),
            "FINORA_STATEMENT_SECRET": secrets.token_hex(24),
            "FINORA_STATEMENT_KEY": base64.b64encode(secrets.token_bytes(32)).decode(),
        }

        def check(overrides):
            env = {k: os.environ[k] for k in ("PATH", "LANG") if k in os.environ}
            probe = (
                "from config.settings import release_drill as c; "
                "assert c.BANK_MODE == 'disabled' and c.BILLING_MODE == 'disabled'; "
                "assert c.ASSISTANT_MODE in ('deterministic', 'disabled'); "
                "assert c.SECURE_SSL_REDIRECT and c.SESSION_COOKIE_SECURE; "
                "assert c.EMAIL_BACKEND.endswith('.dummy.EmailBackend')"
            )
            return subprocess.run([sys.executable, "-c", probe], cwd=workspace,
                                  env={**env, **baseline, **overrides},
                                  capture_output=True, timeout=10, check=False)

        good = check({})
        self.assertEqual(good.returncode, 0, good.stderr.decode())
        for overrides, expected in [
            ({"FINORA_RELEASE_DRILL": "0"}, "explicitly enabled"),
            ({"DJANGO_SECRET_KEY": "change-me"}, "isolated release credential"),
            ({"FRONTEND_ORIGIN": "http://staging.finora.test"}, "Unexpected host/origin"),
            ({"DJANGO_ALLOWED_HOSTS": "api,*"}, "Unexpected host/origin"),
            ({"FINORA_STATEMENT_ENDPOINT": "https://outside.example.test"}, "internal object store"),
            ({"FINORA_STATEMENT_KEY": "invalid"}, "invalid isolated object encryption key"),
            ({"FINORA_STATEMENT_DEV_BOOTSTRAP": "1"}, "Development bootstrap"),
            ({"FINORA_BANK_MODE": "synthetic_test", "FINORA_BANK_ISOLATED_TEST": "1"}, "Banking is disabled"),
            ({"FINORA_ASSISTANT_MODE": "external", "FINORA_ASSISTANT_ISOLATED_TEST": "1"}, "assistant modes"),
        ]:
            with self.subTest(setting=tuple(overrides)):
                denied = check(overrides)
                self.assertNotEqual(denied.returncode, 0)
                self.assertIn(expected, denied.stderr.decode())
                self.assertNotIn(baseline["DJANGO_SECRET_KEY"], denied.stderr.decode())
