# Stage 10: isolated release-package runbook

The release Compose configuration is separate from development. It builds backend (API/worker/Beat/migrations reuse the same image), Next frontend and the existing pinned-source MinIO build. Redis, PostgreSQL and storage are private; the network is internal, no host ports are published, there is no Mailpit or development key generator, Django production settings are used, and banking and billing are explicitly disabled. The assistant uses its deterministic backend only. This is an isolated reference, not externally accessible staging or a production deployment.

## Rehearse

From a clean, reviewed checkout with a local Docker daemon, Compose v2, and Python 3 with the pinned `cryptography` dependency from `backend/requirements.txt`, run:

```sh
bash tests/release/restore/drill.sh
```

Review `stage10-restore.json` only if the process passed. The runner refuses an existing evidence file, external Docker contexts and disabled Python assertions. It generates isolated Compose project names and ephemeral secrets and tears down only its randomly named stacks. Do not run a broad Docker prune or development `down -v` on a user workspace.

For package integration, pass exact Git SHA as `RELEASE_REVISION`, and the absolute paths of separately managed `RELEASE_ENV_FILE`, `RELEASE_DB_ENV_FILE`, and `RELEASE_STORAGE_ENV_FILE`. The application requires `DJANGO_SECRET_KEY`, PostgreSQL credentials, storage credentials and the statement encryption key. Production secure proxy settings are inherited and must only receive forwarding headers from a reverse proxy that overwrites them; no public proxy is provided. SMTP is intentionally nonfunctional. No real provider flags or billing test secrets belong in this environment. `FINORA_BILLING_LOCAL_WEBHOOK_SECRET` is the actual local synthetic hook setting, not a staging secret.

Starter sequence: build all three images from the same clean commit; start the backing services; run the one-shot `migrate` service with no concurrent app writers; start API/frontend/worker/Beat; verify DNS/service health and base routes from the private network. Do not use the production configuration to send mail before supported TLS/provider settings and operator approval. Record image IDs/digests after build; local SHA tags are not signed registry attestations. Frontend, API and worker use non-root app users. PostgreSQL/Redis service entrypoints use their image defaults. References are version tags where digests were not verified.

## Before external staging or any production decision

Add and independently verify trusted TLS/proxy ingress, strict host/header handling, mutually scoped service accounts, supported real email over TLS, managed key and secret-file injection, backup policy and operator access. The drill uses disposable environment secrets only, not a production secret-distribution model. Container registry signing/SBOM, production TLS/email/domain, KMS, regional requirements and approval are open.

The private stack uses `config.settings.release_drill`, which inherits the production provider barriers, pins internal dependencies and the test origin, rejects placeholders and short keys, and suppresses SMTP. The test profile does not replace real private ingress, trusted proxy enforcement, secret custody or a deployment review.
