"""Defensive privacy boundary checks; all identities and payloads are synthetic."""
import hashlib
import uuid
from unittest.mock import patch

from django.conf import settings
from django.test import Client, SimpleTestCase
from django.urls import Resolver404, resolve


class Stage10PrivacyTests(SimpleTestCase):
    def test_deferred_organization_deletion_is_not_a_live_route(self):
        # No destructive route until scope and lifecycle policy are approved.
        with self.assertRaises(Resolver404):
            resolve(f"/api/v1/organizations/{uuid.uuid4()}/deletion-request")

    def test_login_stops_if_rate_limit_storage_is_unavailable(self):
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(client.get("/api/v1/auth/csrf").status_code, 200)
        token = client.cookies[settings.CSRF_COOKIE_NAME].value
        email = "release-privacy-canary@example.test"
        password = "Not a real credential #892"
        with patch(
            "apps.identity.services.cache.add", side_effect=ConnectionError("offline")
        ) as cache_add, patch("apps.identity.views.authenticate") as auth:
            response = client.post(
                "/api/v1/auth/login",
                {"email": email, "password": password},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=token,
                REMOTE_ADDR="192.0.2.10",
            )
        self.assertEqual(response.status_code, 503)
        auth.assert_not_called()
        expected = "rate:" + hashlib.sha256(
            f"login:192.0.2.10:{email}".encode()
        ).hexdigest()
        cache_add.assert_called_once_with(expected, 1, 300)
        self.assertNotIn(email, response.content.decode())
        self.assertNotIn(password, response.content.decode())
        self.assertNotIn("offline", response.content.decode())
        self.assertNotIn(settings.SESSION_COOKIE_NAME, response.cookies)

    def test_login_requires_csrf_before_authentication(self):
        client = Client(enforce_csrf_checks=True)
        with patch("apps.identity.views.authenticate") as auth:
            response = client.post(
                "/api/v1/auth/login",
                {"email": "release-privacy-canary@example.test", "password": "unused"},
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 403)
        auth.assert_not_called()
