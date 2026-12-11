# Phase 2 stabilization checklist

Branch: `optimization/phase-2-stabilization`  
Baseline: `367ac380d7b3d17da0472a93bb0474109a84315b`  
Comparison point: `29bf3ef9084a887f372c08131581937e83e4fa14`

## Baseline and repository

- [x] Fetch and inspect origin; local `main` matched `origin/main` at baseline.
- [x] Compare changes since `29bf3ef`: Admin access-request display/API fields removed in `367ac38`.
- [x] Run baseline frontend tests/build and backend tests.
- [x] Create isolated implementation branch.
- [x] Maintain this checklist with verified completion and blockers.

## Workstreams

- [ ] Authentication, OTP registration recovery, and sessions.
- [ ] Backend authentication, authorization, rate limits, and privacy.
- [ ] Access requests and recoverable role transitions.
- [ ] Admin dashboard data, search, and operational modules.
- [ ] Super Admin governance, audit, settings, and health modules.
- [ ] Conversation isolation, persistence, and offline synchronization.
- [ ] Gemini, RAG, latency, and fallback behavior.
- [ ] Firestore rules, indexes, retention, and data integrity.
- [ ] Vercel/Render deployment and extension integration.
- [ ] Accessibility, responsive behavior, and frontend organization.
- [ ] Automated, emulator, end-to-end, and performance verification.
- [ ] Documentation and final repository/security audit.

## Baseline verification

- Frontend: 3 tests passed; Vite production build passed in about 2 seconds.
- Backend: 30 passed, 2 skipped; Python compile check passed.
- Known baseline issue: production bundle is about 929 kB minified and triggers Vite's 500 kB chunk warning.
- Live deployment: backend `/api/health` returned HTTP 200. Direct browser-origin preflight for an unlisted Vercel origin was rejected by CORS. Live Vercel proxy verification remains to be performed after deployment.
- No production data was changed.

## Stabilization progress (working tree, not yet committed)

### Implemented and locally verified

- Registration OTP is bound to the authenticated Firebase UID, normalized email, challenge ID, purpose, nonce, and HMAC digest. OTP completion no longer sends a separate Firebase verification email, and retries can finish profile finalization after the Firebase email flag is set.
- Password recovery uses EmailJS OTP and one-time reset authorizations. A newer verified reset grant revokes the previously active grant; password changes revoke Firebase refresh tokens.
- Firebase authorization now fails closed for missing/inactive profiles, missing OTP verification, and role-claim inconsistencies. Firestore client rules default-deny sensitive collections and keep public profile creation at the User role.
- Shared Firestore-backed rate-limit buckets, bounded request bodies, privacy redaction before Gemini calls, request IDs, and sanitized HTTP errors are implemented.
- Super Admin access-request review, retryable role-transition reconciliation endpoints, and paginated audit/security-event views are implemented. Health checks now report Firestore operational only after a bounded read succeeds.
- Admin user search uses indexed prefix queries instead of filtering only the first fetched page. Access-request and role-transition composite indexes and new environment-variable examples are included.
- Existing general-mode Gemini requests preserve bounded conversation memory; telemetry and CRM context are redacted before external model calls.
- Knowledge reindexing now creates and verifies a staged Chroma collection and atomically switches the active pointer; the previous index is retained for rollback. The script documentation now accurately limits supported sources to Markdown and text.
- Chroma ingestion no longer deletes the active collection before reindex. Retrieval switches only after the staged collection count is verified; tests cover pointer replacement and active collection selection.

### Verification on the working tree

- Backend: 37 passed, 2 skipped on the latest complete run; Python compile check passed. The recovery/privacy focused rerun passed 7 tests after its added grant-supersession assertions.
- Frontend: 3 tests passed; Vite production build passed. The generated JavaScript remains about 935 kB minified and triggers the existing 500 kB warning.
- Firestore emulator, production Firebase/EmailJS/Gemini, Vercel proxy, Render deployment, browser E2E, and load tests were not run.
- Tests that import the Gemini service generate `:memory:.ses` artifacts; those are removed from the working tree after test runs.
- A troubleshooting import attempt unexpectedly entered the legacy ingest script's live embedding phase. It was interrupted before embedding completed and before any Chroma write. Regression tests now import only the provider-free pointer helper. The live Chroma database files remain unmodified by this work.

### Remaining work / known blockers

- Registration recovery, multi-tab/session-expiration warning, full request cancellation on account switching, durable offline sync, and Chrome extension flows still need targeted integration tests and further implementation.
- Firestore-backed limits use a shared global counter document per feature; high concurrency can create contention. Client IP is taken from the direct ASGI peer until a trusted proxy policy is configured.
- Firestore local/emulator rules tests and production index deployment are pending. Legacy accounts missing explicit status/OTP fields fail closed by default; the provisioning script now supports an explicit, UID-bound reconciliation of a Firebase-enabled, Firebase-email-verified legacy profile and records that action in the audit log. This reconciliation path was exercised for the authorized UID in this session.
- The dashboards still have visible modules without real backing implementations (including admin-managed document upload/approval/versioning despite the safer CLI reindex flow, AI analytics/report export, configuration, retention/data management, maintenance controls, quotas, and service checks). Metrics are labeled unavailable where unsupported.
- No before/after AI answer-quality or retrieval benchmark and no concurrency benchmark have been completed. Provider integration and deployment checks require configured credentials and authorized environments.
- Do not merge or deploy this branch until the remaining auth, dashboard, Firestore, browser, extension, and deployment verification is complete.
