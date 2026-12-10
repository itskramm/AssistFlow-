# AssistFlow administration architecture

## Current implementation boundary

Firebase Authentication remains the single sign-in provider. Firebase ID tokens are sent to FastAPI, which validates signature, expiry and revocation with Firebase Admin SDK, checks `email_verified`, then reads `users/{uid}` before authorizing. For administrators, the custom claim and Firestore role must match. Account status is checked on every protected request, so a status change or role mismatch takes effect without waiting for an ID-token refresh. New public registrations are forced to the `User` role; `access_type` is legacy profile data and is never used for authorization.

```mermaid
flowchart LR
  Browser[Existing React login / chat] -->|Firebase ID token| API[FastAPI]
  API --> Verify[Firebase Admin token verification]
  Verify --> Auth[Firebase Auth: enabled, verified, claims]
  Verify --> DB[(Cloud Firestore: users/{uid} authorization record)]
  API -->|user role| Chat[Existing Gemini + Chroma RAG / offline cache]
  API -->|admin role| Admin[Admin dashboard and account controls]
  API -->|superadmin role| Super[Superadmin dashboard and measured health]
  Chat --> DB
```

## Permission matrix

| Capability | User | Admin | Superadmin |
|---|---:|---:|---:|
| Existing chatbot, authorized own history, feedback | Yes | Yes | Yes |
| Read current identity | Yes | Yes | Yes |
| Read account counts and search users | No | Yes | Yes |
| Suspend/reactivate regular users | No | Yes | Yes |
| Manage administrator roles, knowledge, AI settings, maintenance | No | No | Not implemented |
| Read system health endpoint | No | No | Yes |

Signup never accepts a role. The backend does not treat a frontend role, `access_type`, URL, or hidden control as authority.

## Collections and access

Existing data remains in `users/{uid}`, with unbounded conversation and history records already separated into `conversations` and `history` subcollections. Client Firestore rules continue to allow owners to access their own records and deny client role/status changes. New server-side collection names used by the implementation are:

| Collection | Purpose | Current state |
|---|---|---|
| `users` | Existing profile and server-managed `role` / `status` | Active |
| `audit_logs` | Server-recorded status changes and initial provisioning | Writes implemented; no client access |
| `usage_metrics` | Optional aggregated AI metrics document | Read-only dashboard source; no producer yet |

All other requested collections (knowledge documents, versions, feedback, security events, system metrics/settings, announcements, OTP challenges) are not added. Firestore's unmatched paths remain denied by default. No database reset or data migration is performed.

## API

| Endpoint | Access | Purpose |
|---|---|---|
| `GET /api/me` | Verified signed-in user | Current UID, server-derived role, basic profile fields |
| `GET /api/admin/overview` | Admin/superadmin | Firestore user counts and any explicitly populated usage metrics |
| `GET /api/admin/users` | Admin/superadmin | Bounded account list and search |
| `PATCH /api/admin/users/{uid}/status` | Admin/superadmin | Suspend/reactivate regular users only; audit record written |
| `GET /api/superadmin/health` | Superadmin | FastAPI and Firestore measured through successful request; other providers unverified |
| Existing `/api/chat`, `/api/offline-query`, `/api/feedback` | Verified active user or higher | Existing chat/feedback features, now token-protected |

The frontend redirects the existing authenticated session to `/chat`, `/admin` or `/superadmin` using `/api/me`. Backend checks remain authoritative. Vercel's Vite static deployment serves the app entry point; verify deep-link fallback in the target Vercel project. The two Chrome extension clients currently make chat/feedback calls without Firebase ID tokens, so their online API calls are denied by this change until a token bridge using the existing Firebase account is implemented. Local bundled FAQ fallback remains available.

## Authentication and EmailJS status

Firebase email/password login, Firebase verification links, password reset, remember-me persistence and refreshed Firebase tokens are already in the web client. Public registrations are now forced to the regular role. Existing EmailJS signup OTP is still generated and verified in browser JavaScript and therefore is **not a trusted security control**; Firebase's verified-email claim is enforced by FastAPI. A server-issued EmailJS challenge, backend password recovery OTP and administrator invitation flow are not implemented. Do not describe browser OTP as secure server-side verification.

## Provisioning the first superadministrator

Use an already existing, enabled, email-verified Firebase UID whose `users/{uid}` profile exists. Run on an authorized server with Application Default Credentials:

```sh
cd backend
ASSISTFLOW_PROVISION_SUPERADMIN=CONFIRM:<uid> \
  python scripts/provision_superadmin.py <uid>
```

The script sets the Firebase `role=superadmin` claim, updates the server-managed user profile role/status and writes an audit entry. Sign out and sign in again to refresh claims. It creates no Firebase account and has no public endpoint. The claim is set before the profile update, so an interrupted operation leaves an inconsistent state that is denied until safely rerun.

## Deployment configuration

- Backend: install `backend/requirements.txt`; configure Firebase Admin Application Default Credentials or `GOOGLE_APPLICATION_CREDENTIALS`; set the Firebase project context; retain existing Gemini/Chroma/SQLite configuration.
- Frontend: retain existing `VITE_FIREBASE_*` values and `VITE_BACKEND_URL`.
- Firebase: deploy existing `firestore.rules` and `firestore.indexes.json`; no new client-write rule is required for admin operations because they use server SDK and validate permissions in FastAPI.
- Vercel/Render: configure production CORS to the actual web origins before production use (current FastAPI CORS remains wildcard).
- No Firebase, Gemini, or EmailJS live integration was exercised in this environment.

## Rollback

Switch back to the branch that preceded `feat/admin-superadmin-management`. No database deletion or schema migration is required. To revoke the provisioned role, an authorized operator must remove/update the custom role claim and restore the profile role consistently; inconsistent records deny access. Keep Firestore data and audit records during rollback.

## Remaining work before merge

This is an authorization foundation and partial admin shell, not completion of the requested management suite. Secure backend EmailJS OTP/recovery/invitations, administrator invitation/role lifecycle APIs, final-superadmin protection, a shared-auth Chrome extension token bridge, knowledge document lifecycle and Chroma indexing, actual analytics instrumentation, reports/announcements/settings/maintenance, comprehensive security rules/indexes, audit/security monitoring, rate limiting/request-size enforcement, production CORS, and end-to-end Firebase Emulator and deployed integration verification remain outstanding. Dashboard modules not backed by implemented APIs explicitly show that they are unavailable.
