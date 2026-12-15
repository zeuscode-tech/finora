"""Prepare one ephemeral trust root and invoke private target-network Chromium."""
import hashlib
import json
from pathlib import Path
import ssl
import subprocess

FILES = Path(__file__).resolve().parent


def run_browser(compose, tls, oracle, password):
    def openssl(*args):
        subprocess.run(("openssl", *args), cwd=tls, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=True)

    def sha():
        return hashlib.sha256(ssl.PEM_cert_to_DER_cert((tls / "ca.pem").read_text())).hexdigest()

    tls.mkdir(mode=0o700)
    (tls / "nginx.conf").write_bytes((FILES / "browser.nginx.conf").read_bytes())
    openssl("req", "-x509", "-newkey", "rsa:3072", "-nodes", "-days", "1",
            "-subj", "/CN=Finora disposable restore browser trust",
            "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
            "-addext", "keyUsage=critical,keyCertSign,cRLSign",
            "-keyout", "ca.key", "-out", "ca.pem")
    openssl("req", "-new", "-newkey", "rsa:2048", "-nodes",
            "-subj", "/CN=staging.finora.test", "-keyout", "server.key", "-out", "server.csr")
    (tls / "server.ext").write_text(
        "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n"
        "extendedKeyUsage=serverAuth\nsubjectAltName=DNS:staging.finora.test\n"
    )
    openssl("x509", "-req", "-in", "server.csr", "-CA", "ca.pem", "-CAkey", "ca.key",
            "-CAcreateserial", "-days", "1", "-extfile", "server.ext", "-out", "server.pem")
    (tls / "ca.key").unlink()
    (tls / "server.key").chmod(0o600)
    (tls / "ca.pem").chmod(0o644)

    compose("build", "browser-check", overlay=True)
    compose("up", "-d", "browser-tls", overlay=True)
    packet = {
        "account_id": oracle["account_id"], "organization_id": oracle["organization_id"],
        "known_balance": oracle["known_balance"], "old_session": oracle["session_cookie"],
        "csv_id": oracle["report_proof"]["csv"], "csv_sha256": oracle["report_proof"]["report"]["csv_sha256"],
        "snapshot_id": oracle["report_proof"]["snapshot"],
        "snapshot_fingerprint": oracle["report_proof"]["report"]["fingerprint"],
        "snapshot_expires_at": oracle["report_proof"]["report"]["snapshot_expires_at"],
        "ca_sha256": sha(), "password": password,
    }
    result = json.loads(compose("run", "--rm", "-T", "--no-deps", "browser-check",
                                data=json.dumps(packet).encode(), capture=True, overlay=True))
    assert result["restored_browser_csv_sha256"] == packet["csv_sha256"]
    assert result["restore_browser_ca_sha256"] == packet["ca_sha256"]
    assert result["restored_browser_recorded_balance"] == packet["known_balance"]
    assert result["restored_browser_snapshot_fingerprint"] == packet["snapshot_fingerprint"]
    assert result["restored_browser_old_session_denied"] is result["restored_browser_fresh_login"] is True
    return result
