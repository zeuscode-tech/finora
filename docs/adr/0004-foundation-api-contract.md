# ADR 0004 — Reconcile foundation HTTP contracts

11 December 2026. Stage 02 OpenAPI remains the base contract; version 1.0.1 documents tested Stage 04 behavior and leaves financial routes untouched.

- Successful verification, login, logout, recovery request and reset return `200` because they return a result or replace session state without creating a separately addressable resource. Registration and invitation creation/acceptance return `201`; ownership transfer returns `200` with the updated membership.
- `new_password` is the single reset input. `/me` is the canonical current-user profile route, including IANA timezone; `/auth/me` stays a deprecated working alias until clients migrate. CSRF bootstrap, verification resend and membership lookup are explicitly documented; infrastructure health routes have a root server override.
- Organization, membership, invitation and audit lists use `items` and `meta` with UUID cursor and limit. Member responses include `user_id` and email, because owner team administration requires both. Errors use `{code,message,request_id,details}` consistently.
- Ownership transfer requires the target membership ID, password reauthentication and `TRANSFER` confirmation. Financial posting idempotency remains unchanged. Stage 02 generic `Idempotency-Key` and `If-Match` headers on these existing foundation routes were removed where no mechanism was implemented; transaction serialization and unique invitation constraints are enforced separately. Future optimistic concurrency and response replay require a specific design and tests before advertising either header as supported.
- Organization deletion requests are explicitly deferred until the retention, export and recovery lifecycle has a safe implementation. An unimplemented endpoint must not return a fabricated success.

This ADR does not imply all Stage 04 operations conform; CI contract tests and the API matrix record actual coverage and remaining differences.
