# Phase 2 stabilization: implementation notes

This document describes the current implementation branch. It is not a production readiness certification.

## Current request path

```mermaid
flowchart LR
  UI[React application and Firebase Auth] -->|Firebase ID token| V[Vercel same-origin /api proxy]
  V --> F[FastAPI]
  F --> A[Firebase Admin token validation]
  A --> D[(Cloud Firestore profiles, conversations, usage, audits)]
  F --> R[Privacy redaction and rate limits]
  R --> G[Gemini]
  R --> C[ChromaDB RAG]
  F --> O[SQLite and local FAQ fallback]
  F --> E[EmailJS OTP delivery]
```

Firebase custom claims and `users/{uid}` authorization records must agree for administrative roles. API authorization requires a verified Firebase email, active Firestore status, completed OTP verification, and a stable authorization state. The Firestore Admin SDK bypasses rules, so backend routes still enforce these checks independently.

Knowledge ingestion builds a new immutable Chroma collection, verifies its chunk count, and atomically replaces the `active_knowledge_collection` pointer. Existing collections remain available for rollback. Chat retrieval reads that pointer and falls back to the legacy `assistflow_knowledge` collection when no pointer exists. This protects the current retrieval collection from a failed batch ingestion; it does not yet provide document-level admin upload, approval, versioning, or Firestore metadata management. The source loader supports Markdown and text; PDF parsing is not implemented.

## Effective role boundaries

| Capability | User | Admin | Super Admin |
| --- | --- | --- | --- |
| Chat and own authorized data | Yes | Yes | Yes |
| Admin operational APIs | No | Yes | Yes |
| Suspend/reactivate regular users | No | Yes | Yes |
| Manage knowledge documents | Not implemented | Not complete | Not complete |
| Review admin access requests | No | No | Yes |
| Assign/remove Admin role | No | No | Yes, recoverable saga |
| Assign Super Admin in public flows | No | No | No; trusted provisioning script only |
| Audit/security event viewer | No | No | Yes |
| Global configuration and maintenance | No | No | Not complete |

Public access-type selection is only a request. The profile role remains `User`; a Super Admin must approve an Admin request. Super Admin provisioning remains a separately authorized command-line operation against an existing UID.

## OTP and recovery data

`otp_challenges` records contain a keyed digest, nonce, purpose, UID/email binding, challenge identifier, counters, and timestamps. They do not contain plaintext codes. Reset authorization tokens are returned once and only a keyed token digest is persisted. `password_reset_active` points at the single current grant for an account so issuing another grant revokes the previous one. These collections have no client-access rules.

Use the existing backend environment names. New shared rate limit records require `RATE_LIMIT_HMAC_KEY` (or the existing OTP key fallback). Set secret values through the deployment secret manager; never commit them. The backend examples include the OTP and recovery quotas. The frontend inactivity timeout defaults to 30 minutes and can be set with `VITE_INACTIVITY_TIMEOUT_MS`.

Super Admin provisioning can explicitly reconcile only a profile where both `status` and `otp_verified` fields are absent, provided the Firebase identity is enabled and its email is already verified, the profile UID/email and legacy User role match, and `created_at` exists. This requires a second UID-specific environment confirmation and writes a separate audit event. New/incomplete registrations and partially populated authorization records are rejected.

EmailJS provider acceptance is not proof of inbox delivery. Recovery uses `EMAILJS_RECOVERY_CODE_TEMPLATE_ID` with the existing signup template as fallback. The access decision notice is optional and requires `EMAILJS_ACCESS_DECISION_TEMPLATE_ID`.

## Firestore changes

- Added composite indexes for access-request and pending role-transition lists.
- Client rules remain default-deny for collections without explicit match rules, including OTP, reset grants, rate limits, access requests, audit logs, security events, and system settings.
- Local code changes do not deploy these indexes/rules. Deploy only after emulator validation and review; no production data migration was run.
- Legacy authorization records without explicit active status and completed OTP verification fail closed. Inventory and dry-run reconciliation are still required before handling historical users.

## Rollback

No production migration, database reset, deployment, or main merge was performed. To discard this implementation locally, switch away from `optimization/phase-2-stabilization` and delete the branch only after preserving any needed working-tree changes. For a deployed rollback later, restore the prior application build and rules/index deployment as a coordinated change; never delete the new authorization records as a rollback step.

## Verification limits

See [the phase checklist](PHASE2_CHECKLIST.md) for exact local test output and outstanding work. Production readiness requires emulator, browser, extension, provider, deployment, and concurrency verification that has not been performed in this environment.
