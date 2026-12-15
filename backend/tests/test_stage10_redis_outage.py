"""Actual Redis transport loss and recovery; only an isolated relay is stopped."""
from contextlib import contextmanager
import os
import select
import socket
import socketserver
import threading
import time
import unittest
from urllib.parse import urlsplit, urlunsplit
import uuid

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core import mail
from django.db import connection
from django.test import Client, TransactionTestCase, override_settings
from django.utils import timezone

from apps.identity.models import IdentityToken


class Relay(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, port, upstream):
        self.upstream = upstream
        self.stop = threading.Event()
        super().__init__(("127.0.0.1", port), RelayHandler)


class RelayHandler(socketserver.BaseRequestHandler):
    def handle(self):
        try:
            with socket.create_connection(self.server.upstream, timeout=1) as upstream:
                peers = {self.request: upstream, upstream: self.request}
                while not self.server.stop.is_set():
                    readable, _, _ = select.select(tuple(peers), (), (), 0.05)
                    for origin in readable:
                        packet = origin.recv(8192)
                        if not packet:
                            return
                        peers[origin].sendall(packet)
        except OSError:
            return  # Expected when the isolated path is terminated.


@contextmanager
def redis_path(upstream, port=0):
    relay = Relay(port, upstream)
    serving = threading.Thread(target=relay.serve_forever, kwargs={"poll_interval": 0.05})
    serving.start()
    try:
        yield relay.server_address[1]
    finally:
        relay.stop.set()
        relay.shutdown()
        relay.server_close()
        serving.join(timeout=2)


@unittest.skipUnless(os.getenv("FINORA_STAGE10_REDIS_DRILL") == "1", "Dedicated Redis drill")
class AuthenticationRedisOutage(TransactionTestCase):
    def test_sensitive_auth_fails_closed_and_existing_session_recovers_unchanged(self):
        address = urlsplit(settings.CACHES["default"]["LOCATION"])
        if (connection.vendor != "postgresql" or not connection.settings_dict["NAME"].startswith("test_")
                or os.environ.get("DJANGO_SETTINGS_MODULE") != "config.settings.ci"
                or address.scheme != "redis" or address.hostname not in {"localhost", "127.0.0.1"}
                or address.username is not None or address.password is not None):
            self.fail("Drill requires disposable PostgreSQL and local uncredentialed CI Redis")
        upstream = (address.hostname, address.port or 6379)
        email = "outage-" + uuid.uuid4().hex + "@example.test"
        password = "Synthetic outage harness #82"
        user = get_user_model().objects.create_user(email, password, verified_at=timezone.now())
        existing, anonymous = Client(enforce_csrf_checks=True), Client(enforce_csrf_checks=True)

        def post(client, route, payload):
            token = client.get("/api/v1/auth/csrf").json()["csrfToken"]
            return client.post("/api/v1/auth/" + route, payload, content_type="application/json",
                               HTTP_X_CSRFTOKEN=token)

        credentials = {"email": email, "password": password}
        with redis_path(upstream) as port:
            cache_url = urlunsplit((address.scheme, f"127.0.0.1:{port}", address.path,
                                    address.query, address.fragment))
            config = {"default": {**settings.CACHES["default"], "LOCATION": cache_url,
                      "OPTIONS": {"socket_timeout": 1, "socket_connect_timeout": 1,
                                  "retry_on_timeout": False}}}
            with override_settings(CACHES=config):
                self.assertEqual(post(existing, "login", credentials).status_code, 200)
        # The primary Redis service stays alive; only this app-side listener was removed.
        session_before = existing.cookies[settings.SESSION_COOKIE_NAME].value
        sessions = Session.objects.count()
        tokens = IdentityToken.objects.count()
        sent = len(mail.outbox)
        with override_settings(CACHES=config):
            started = time.monotonic()
            for name, payload in [("login", credentials), ("password/request", {"email": email})]:
                response = post(anonymous, name, payload)
                self.assertEqual(response.status_code, 503)
                body = response.json()
                self.assertEqual(body["code"], "rate_limit_unavailable")
                self.assertEqual(body["message"], "Authentication temporarily unavailable.")
                self.assertNotIn(email, response.content.decode())
                self.assertNotIn(cache_url, response.content.decode())
            seconds = time.monotonic() - started
            self.assertLess(seconds, 5, "Unavailable dependency must not block the two requests indefinitely")
            self.assertNotIn(settings.SESSION_COOKIE_NAME, anonymous.cookies)
            self.assertEqual(Session.objects.count(), sessions)
            self.assertEqual(IdentityToken.objects.count(), tokens)
            self.assertEqual(len(mail.outbox), sent)
            me = existing.get("/api/v1/auth/me")
            self.assertEqual((me.status_code, me.json()["id"]), (200, str(user.pk)))
        with redis_path(upstream, port):
            with override_settings(CACHES=config):
                self.assertEqual(post(anonymous, "login", credentials).status_code, 200)
                self.assertEqual(existing.cookies[settings.SESSION_COOKIE_NAME].value, session_before)
                self.assertEqual(post(anonymous, "password/request", {"email": email}).status_code, 200)
        self.assertEqual(IdentityToken.objects.count(), tokens + 1)
        self.assertEqual(len(mail.outbox), sent + 1)
        print(f"FINORA_REDIS_OUTAGE denied=2 existing_session_ok=1 recovered=2 seconds={seconds:.3f}", flush=True)
