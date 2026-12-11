"""Real HTTP smoke against Compose, including the development email sink."""

import http.cookiejar
import json
import re
import time
import urllib.error
import urllib.request

BASE = "http://localhost:3000"
MAIL = "http://localhost:8025"
cookies = http.cookiejar.CookieJar()
client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookies))


def request(path, data=None, *, method=None):
    body = None if data is None else json.dumps(data).encode()
    headers = {"Content-Type": "application/json"} if body is not None else {}
    if body is not None:
        csrf = next((c.value for c in cookies if c.name == "csrftoken"), None)
        if csrf:
            headers["X-CSRFToken"] = csrf
        headers["Origin"] = BASE
    req = urllib.request.Request(BASE + path, data=body, method=method, headers=headers)
    with client.open(req, timeout=10) as response:
        return response.status, response.read().decode()


for attempt in range(40):
    try:
        assert request("/")[0] == 200
        break
    except (urllib.error.URLError, AssertionError):
        if attempt == 39:
            raise
        time.sleep(3)

assert request("/api/v1/auth/csrf")[0] == 200
assert request("/api/v1/auth/register", {"email": "smoke@example.test", "password": "Safe long passphrase #927"})[0] == 201

for attempt in range(20):
    with urllib.request.urlopen(MAIL + "/api/v1/messages", timeout=10) as response:
        messages = json.load(response).get("messages", [])
    if messages:
        break
    time.sleep(1)
assert messages, "Verification email never reached Mailpit"
message_id = messages[0]["ID"]
with urllib.request.urlopen(MAIL + "/api/v1/message/" + message_id, timeout=10) as response:
    email = json.load(response)
match = re.search(r"token=([^\s]+)", email.get("Text", ""))
assert match, "Verification link missing from actual email"
assert request("/api/v1/auth/verify-email", {"token": match.group(1)})[0] == 200
assert request("/api/v1/auth/login", {"email": "smoke@example.test", "password": "Safe long passphrase #927"})[0] == 200
status, body = request("/api/v1/organizations", {"name": "Smoke Company", "base_currency": "USD", "timezone": "UTC", "reporting_start": "2026-01-01"})
assert status == 201, body
organization = json.loads(body)["id"]
assert request("/api/v1/organizations/" + organization)[0] == 200
assert request("/api/v1/organizations/" + organization + "/audit-events")[0] == 200
assert request("/api/v1/auth/logout", {})[0] == 200
try:
    request("/api/v1/organizations/" + organization)
except urllib.error.HTTPError as error:
    assert error.code in (401, 403)
else:
    raise AssertionError("Revoked browser session retained organization access")
print("HTTP + Mailpit smoke passed: registration, verification, login, organization, audit and logout")
