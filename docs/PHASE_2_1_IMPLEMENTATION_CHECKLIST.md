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
- [x] Add bounded Firestore account aggregates for completed and OTP/email-verified profiles, account roles/status, pending requests, and completed registrations by period.
- [x] Add server-timestamped login, app-activity, and chatbot-activity tracking with five-minute write throttling and 24-hour/7-day/30-day counts.
- [x] Record chatbot requests in unique `usage_events` documents and update daily aggregates atomically with bounded retries and duplicate prevention.
- [x] Add schema-versioned outcomes, response source counters, and bounded cumulative latency histograms with median/p95 upper-bound estimates.
- [x] Add independent overview/system-health requests, manual and visible-tab 45-second refresh, focus/online refresh, token refresh, cancellation, timeout, stale-data preservation, and mutation refresh.
- [x] Connect the AI Analytics navigation module to aggregate-only bounded analytics with period/source/outcome filters and source/outcome breakdowns.
- [x] Restrict regular administrator user listing to regular accounts; add role/status filtering, administrator-only listing, appointment date, verification, login, and activity fields.
- [x] Add evidence-based health probes for FastAPI, authenticated Firebase Auth, Firestore, recent Gemini outcomes, Chroma, SQLite, EmailJS configuration, Vercel request evidence, and the metrics recorder.
- [x] Add normalized email/name prefix fields for new registrations, case-insensitive prefix queries, Firestore indexes, and a bounded, cursor-driven legacy-field backfill script.
- [ ] Implement durable replay after all bounded metric writes fail. Successful writes are atomic and survive restart; exhausted failures are currently visible only in process-local health evidence.
- [ ] Split retrieval, generation, end-to-end HTTP, and client-observed latency; current latency is backend chat-service processing time only.
- [x] Add verified feedback date/rating/source/exact-UID filters, totals, cursor pagination, and bounded authorized CSV export.
- [x] Connect bounded user, AI usage, latency, feedback, offline, and Super Admin activity CSV/print reports; knowledge exports state unavailable metadata.
- [ ] Add feedback source breakdown counters; current source-level feedback totals are unavailable.
- [ ] Connect knowledge-base document/job metrics and authorized document management.
- [ ] Add audit/security summary dashboards and governance report filters/exports.
- [ ] Run the normalized search-field backfill against the authorized Firebase project; legacy profiles without those fields will not match until it is run.
- [ ] Firestore cost/read/write and chatbot latency benchmarks.
- [x] Backend and existing frontend automated regression suites.
- [ ] Playwright coverage for dashboard refresh, logout isolation, search, tables, and charts.
- [ ] Emulator-backed and controlled metric reconciliation tests.
- [ ] Local and production integration checks (only where credentials/access permit).

Verification so far: backend `72 passed, 2 skipped`; frontend `5 passed`; frontend production build succeeds with the existing large-bundle warning; Firestore indexes JSON parses; `git diff --check` passes.
No emulator-backed, live deployment, controlled metric reconciliation, or performance benchmark has been performed.

## Known scope limits to verify before merge

This repository snapshot has no newer remote implementation beyond the audited
commit. Firebase Auth account totals remain unavailable because no bounded
trusted Auth aggregate exists. Activity metrics begin only after the new
heartbeat is deployed and users return. The Firestore event and daily aggregate
are atomic when stored, but a total Firestore outage after retries cannot be
replayed after restart; the failure signal is process-local. Latency percentiles
are histogram upper bounds for chat-service processing time, not retrieval,
generation, full HTTP, or browser latency. Legacy daily aggregates remain
incomplete. New name/email prefix searches are case-normalized, but legacy
profiles require the provided bounded backfill script before they are searchable
with those fields. Knowledge metrics/management, feedback source breakdowns,
audit/security summary dashboards, live integrations, controlled reconciliation,
and performance benchmarks remain outstanding.
