# Phase 2.1 implementation checklist

Baseline: remote `origin/main` was fetched and is unchanged at
`3426525796a13d92a3b38498ca266fa80cd4a0a3`. Worktree was clean. Baseline
verification: `test_usage_metrics.py` and `test_authz.py` (10 passed).

Branch: `optimization/phase-2.1-dashboard-data`.

## Work tracking

- [x] Fetch remote, record audited/current commit, compare changes, and branch.
- [x] Confirm current user pagination endpoint contains the undefined `page` reference.
- [x] Fix cursor pagination with a `limit + 1` lookahead and last-returned-document cursor.
- [x] Convert Firestore query errors into a sanitized 503 response.
- [x] Add coverage for empty, short, exact-limit, multi-page, invalid-cursor, email-prefix, and query-failure cases.
- [x] Distinguish a missing daily usage document from a recorded zero and render zero-height bars for zero activity.
- [x] Run the full backend test suite and current frontend Node tests.
- [ ] Complete trusted account and activity aggregates (Firebase Auth, OTP, activity windows).
- [ ] Durable, idempotent chatbot metric event recording and recovery.
- [ ] Latency distributions and accurate daily/timezone buckets.
- [ ] Independent, stale-safe dashboard polling and error states.
- [ ] Real AI Analytics, reports, knowledge metrics, and administrative activity views.
- [ ] Administrator-only account listing and server-confirmed mutation refresh.
- [ ] Feedback filtering/export and statistics.
- [ ] Evidence-based service health and independently loaded overview/health.
- [ ] Firestore cost/read/write and chatbot latency benchmarks.
- [ ] Frontend, backend, emulator, and controlled metric reconciliation tests.
- [ ] Local and production integration checks (only where credentials/access permit).

Verification so far: backend `53 passed, 2 skipped`; frontend `5 passed`.
No emulator-backed or live deployment reconciliation has been performed.

## Known scope limits to verify before merge

This repository snapshot has no newer remote implementation beyond the audited
commit. The current UI still labels AI Analytics and several other modules as
unconnected. The current overview only counts Firestore user profiles and
existing daily aggregate documents; it does not yet reconcile Firebase Auth,
track active users, or provide latency percentiles. Search uses bounded Firestore
prefix queries, but name prefix matching is case-sensitive and no normalized
search-field backfill exists. These are outstanding, not completed features.
