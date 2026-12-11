# ADR 0003 — Local S3-compatible development store

11 December 2026. Stage 04 originally specified MinIO for the local development S3 service. The pinned `minio/minio` image was unavailable from Docker Hub; `quay.io/minio/minio` returned HTTP 401 on GitHub Actions for the pinned release. The Compose smoke jobs failed before building the application (runs 48765531501 and 48765705677).

Use the official `adobe/s3mock:5.2.3` Docker image for **local development only**, with a named persistent volume. Adobe documents its S3-compatible test API and non-root persistent volume configuration. This satisfies the architecture's local storage interface without claiming production compatibility or provider selection. Do not expose this service publicly or store real financial data in it. The production object-store selection and integration remain separate Stage 05 decisions.
