"""Self-contained fresh-source/target rehearsal. Output is sanitized evidence only."""
import base64
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import time
import zipfile
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from browser_gate import run_browser

ROOT = Path(__file__).resolve().parents[3]
AAD = b"Finora Stage 10 isolated backup envelope v1"
OUTPUT = ROOT / "stage10-restore.json"


def pack(path, key, entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            z.writestr(name, data)
    n = secrets.token_bytes(12)
    path.write_bytes(n + AESGCM(key).encrypt(n, buf.getvalue(), AAD))


def unpack(path, key):
    data = path.read_bytes()
    buf = AESGCM(key).decrypt(data[:12], data[12:], AAD)
    with zipfile.ZipFile(io.BytesIO(buf)) as z:
        assert sorted(z.namelist()) == ["database", "objects"]
        return {x: z.read(x) for x in z.namelist()}


def run(*cmd, data=None, capture=False, env=None):
    result = subprocess.run(cmd, input=data, stdout=subprocess.PIPE if capture else None,
                            env=env, check=True, cwd=ROOT)
    return result.stdout


def config(path, master, password):
    creds = {
        "POSTGRES_DB": "finora_restore",
        "POSTGRES_USER": "finora",
        "POSTGRES_PASSWORD": secrets.token_hex(24),
        "DJANGO_SECRET_KEY": secrets.token_hex(48),
        "FINORA_STATEMENT_KEY": base64.b64encode(master).decode(),
        "MINIO_ROOT_USER": "finora" + secrets.token_hex(8),
        "MINIO_ROOT_PASSWORD": secrets.token_hex(24),
        "RESTORE_USER_PASSWORD": password,
    }
    creds.update(FINORA_STATEMENT_ACCESS=creds["MINIO_ROOT_USER"],
                 FINORA_STATEMENT_SECRET=creds["MINIO_ROOT_PASSWORD"])
    for dest, values in [
        (path, {k:v for k,v in creds.items() if not k.startswith("MINIO_ROOT_")}),
        (path.with_suffix(".db.env"), {k:v for k,v in creds.items() if k.startswith("POSTGRES_")}),
        (path.with_suffix(".storage.env"), {k:v for k,v in creds.items() if k.startswith("MINIO_ROOT_")}),
    ]:
        with os.fdopen(os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
            f.write("".join(f"{k}={v}\n" for k, v in values.items()))


def main():
    if not __debug__ or os.environ.get("DOCKER_HOST") or os.environ.get("DOCKER_CONTEXT"):
        raise SystemExit("Use the local Docker context with assertions enabled.")
    if run("docker","context","show",capture=True).strip() not in (b"default", b"desktop-linux"):
        raise SystemExit("Refusing an unapproved Docker context.")
    if OUTPUT.exists():
        raise SystemExit("Remove or move the prior sanitized restore evidence explicitly.")
    revision = run("git","rev-parse","HEAD",capture=True).decode().strip()
    # Docker build sends the checkout context; never include drill secrets in it.
    with tempfile.TemporaryDirectory(prefix="finora-drill-", dir="/tmp") as tmp:
        d = Path(tmp)
        suffix = secrets.token_hex(8)
        passphrase = secrets.token_hex(20)
        object_key = AESGCM.generate_key(bit_length=256)
        backup_key = AESGCM.generate_key(bit_length=256)
        stacks = []
        browser_tls = d / "browser-tls"
        for name in ("source", "target"):
            env_path = d / (name + ".env")
            config(env_path, object_key, passphrase)
            env = dict(os.environ, RELEASE_REVISION=revision, RELEASE_ENV_FILE=str(env_path),
                       RELEASE_DB_ENV_FILE=str(env_path.with_suffix(".db.env")),
                       RELEASE_STORAGE_ENV_FILE=str(env_path.with_suffix(".storage.env")),
                       RELEASE_BROWSER_TLS_DIR=str(browser_tls))
            project = "finora-drill-" + suffix + "-" + name
            def compose(*args, data=None, capture=False, overlay=False, _env=env, _project=project):
                extra = ("-f", "tests/release/restore/browser.compose.yaml") if overlay else ()
                return run("docker","compose","-f","infrastructure/release/compose.yaml",
                           *extra, "-p",_project,*args,data=data,capture=capture,env=_env)
            stacks.append(compose)
        src,tgt = stacks
        fixture_bytes = (ROOT / "tests/release/restore/fixture.py").read_bytes()

        def fixture(compose, action, data=None):
            if data is None:
                return compose("run","--rm","-T","--no-deps","-e","RESTORE_ACTION="+action,
                               "api","python","-",data=fixture_bytes,capture=True)
            # Pass programming text as argv and keep the payload on stdin; argv contains no secret.
            return compose("run","--rm","-T","--no-deps","-e","RESTORE_ACTION="+action,
                           "api","python","-c",fixture_bytes.decode(),data=data,capture=True)

        try:
            src("build", "api", "storage", "frontend")
            src("up","-d","--wait","db","redis","storage")
            src("run","--rm","-T","migrate")
            src("run","--rm","-T","api","python","manage.py","seed_currencies")
            oracle = json.loads(fixture(src,"seed"))
            src("up","-d","--no-build","worker")
            oracle["statement_proof"] = json.loads(fixture(src,"statement"))
            report = fixture(src,"capture")
            src("stop","-t","30","worker")
            oracle["report_proof"] = json.loads(fixture(src,"queue",report))
            oracle["last_fixture_commit_at"] = oracle["report_proof"].pop("source_quiescent_watermark")
            # No API/worker/Beat processes are running here: fixture has returned and writers are quiesced.
            start = time.monotonic()
            pg = src("exec","-T","db","pg_dump","-U","finora","-d","finora_restore","-Fc",
                     "--no-acl","--no-owner",capture=True)
            objects = fixture(src,"export")
            envelope = d / "encrypted-backup"
            pack(envelope, backup_key, {"database":pg,"objects":objects})
            seal_time = time.monotonic()-start
            actual = envelope.read_bytes()
            bad = d / "corrupt"
            bad.write_bytes(actual[:-1] + bytes([actual[-1] ^ 1]))
            for test, key in [(bad, backup_key), (envelope, AESGCM.generate_key(bit_length=256))]:
                try:
                    unpack(test,key)
                except InvalidTag:
                    pass
                else:
                    raise AssertionError("Corrupt backup or wrong key accepted")
            try:
                unpack(d/"missing",backup_key)
            except FileNotFoundError:
                pass
            else:
                raise AssertionError("Missing backup accepted")
            del pg,objects
            start = time.monotonic()
            entries = unpack(envelope,backup_key)
            tgt("up","-d","--wait","db","redis","storage")
            tgt("exec","-T","db","pg_restore","-U","finora","-d","finora_restore",
                "--no-owner","--no-acl","--exit-on-error",data=entries["database"])
            fixture(tgt,"restore",entries["objects"])
            tgt("run","--rm","-T","migrate")
            restored = time.monotonic()-start
            check_start = time.monotonic()
            watermark = oracle.pop("last_fixture_commit_at")
            fixture(tgt,"verify",json.dumps(oracle).encode())
            tgt("up","-d","--no-build","--wait","api","frontend","worker","beat")
            recovered_pdf = json.loads(fixture(tgt,"recover",json.dumps(oracle["report_proof"]).encode()))
            browser_proof = run_browser(tgt, browser_tls, oracle, passphrase)
            proof = {
                **browser_proof,
                **recovered_pdf,
                **oracle["statement_proof"],
                "restored_statement_retention_at_fixture_clock": True,
                "historical_snapshot_fingerprint": oracle["report_proof"]["report"]["fingerprint"],
                "restored_export_csv_sha256": oracle["report_proof"]["report"]["csv_sha256"],
                "historical_snapshot_and_export_expiry_preserved": True,
                "expired_snapshot_denied_at_fixture_report_clock": True, "revoked_snapshot_denied": True,
                "checkout": revision, "kind": "isolated-synthetic-restore",
                "verified_at": datetime.now(timezone.utc).isoformat(),
                "last_fixture_commit_at": watermark, "absent_fixture_writes": 0,
                "backup_seconds": round(seal_time,3), "restore_seconds": round(restored,3),
                "verification_seconds": round(time.monotonic()-check_start,3),
                "encrypted_backup_bytes": len(actual),
                "encrypted_backup_sha256": hashlib.sha256(actual).hexdigest(),
                "private_object_ciphertext_sha256": oracle["private_object_sha256"],
                "synthetic_organizations": oracle["organization_count"], "key_version_count": 1,
                "restored_login_and_csrf": True, "old_session_denied": True, "second_tenant_denied": True,
                "wrong_object_key_denied": True, "wrong_backup_key_denied": True,
                "corrupt_backup_denied": True, "missing_backup_denied": True,
                "known_balance_decimal": oracle["known_balance"],
                "immutable_transfer_and_source_digest": oracle["immutable_transfer_and_source_digest"],
                "billing_history_and_invoice_digest": oracle["billing_history_and_invoice_digest"],
                "linked_movements": oracle["linked_movements"],
                "historical_allocations": oracle["historical_allocations"],
                "simulated_billing_invoice_minor_units": oracle["simulated_billing_invoice_minor_units"],
                "limitations": ["fixture does not span all domains", "no PITR or production KMS",
                                "browser covered retained account/CSV only; no deliberately killed worker or full restore-side tombstone proof"],
            }
            fd = os.open(OUTPUT, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd,"w") as f:
                json.dump(proof, f, indent=2)
                f.write("\n")
        finally:
            for stack in reversed(stacks):
                # Random per-process project names and fixed local compose file; never clean a user stack.
                try:
                    stack("down","--volumes","--remove-orphans")
                except subprocess.CalledProcessError:
                    print("Warning: isolated project cleanup failed.")


if __name__ == "__main__":
    main()
