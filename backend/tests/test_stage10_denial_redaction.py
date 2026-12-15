"""Synthetic canaries at identity and private report HTTP denial boundaries."""
import uuid
from unittest.mock import patch

from django.conf import settings
from django.test import Client, SimpleTestCase


class Stage10DenialRedactionTests(SimpleTestCase):
    def test_denied_login_omits_credential_body_from_django_request_log(self):
        client = Client(enforce_csrf_checks=True)
        csrf_url = "/api/v1/auth/csrf"
        login_url = "/api/v1/auth/login"
        self.assertEqual(client.get(csrf_url).status_code, 200)
        csrf = client.cookies[settings.CSRF_COOKIE_NAME].value
        identity = "finora-denial-log-canary@example.test"
        password = "Synthetic-Denial-Password-Canary-892"
        with (
            patch("apps.identity.services.cache.add", return_value=True),
            patch("apps.identity.views.authenticate", return_value=None) as auth,
            self.assertLogs("django.request", level="WARNING") as logs,
        ):
            response = client.post(
                login_url,
                {"email": identity, "password": password},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf,
            )
        self.assertEqual(response.status_code, 400)
        auth.assert_called_once()
        self.assertIn("Bad Request: /api/v1/auth/login", "\n".join(logs.output))
        self.assertIn("Invalid credentials.", response.json()["message"])
        self.assertNotIn(settings.SESSION_COOKIE_NAME, response.cookies)
        visible = "\n".join(logs.output) + response.content.decode()
        for canary in (identity, password, csrf):
            self.assertNotIn(canary, visible)

    def test_private_report_denials_do_not_log_query_canary_or_open_storage(self):
        tenant = uuid.uuid4()
        resource = uuid.uuid4()
        base = f"/api/v1/organizations/{tenant}/reports"
        routes = (
            "exports",
            f"exports/{resource}",
            f"exports/{resource}/download",
            f"snapshots/{resource}",
            f"snapshots/{resource}/evidence",
        )
        client = Client()
        canary = "Synthetic-Private-Report-Query-Canary-893"
        with (
            patch("apps.reporting.views.objects.get") as open_object,
            self.assertLogs("django.request", level="WARNING") as logs,
        ):
            for suffix in routes:
                with self.subTest(route=suffix):
                    response = client.get(f"{base}/{suffix}", {"boundary_check": canary})
                    self.assertEqual(response.status_code, 403)
                    self.assertFalse(response.streaming)
                    self.assertNotIn("Content-Disposition", response)
                    self.assertNotIn(canary, response.content.decode())
                    self.assertEqual(
                        set(response["Cache-Control"].split(", ")), {"private", "no-store"}
                    )
        open_object.assert_not_called()
        self.assertEqual(len(logs.records), len(routes))
        self.assertNotIn(canary, "\n".join(logs.output))
