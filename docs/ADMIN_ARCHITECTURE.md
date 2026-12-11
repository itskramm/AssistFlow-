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
  API -->|published messages| Announcements[(Firestore announcements)]
  Chat --> DB
```

## Permission matrix

| Capability | User | Admin | Superadmin |
|---|---:|---:|---:|
| Existing chatbot, authorized own history, feedback | Yes | Yes | Yes |
| Review privacy-safe feedback records | No | Yes | Yes |
| Read current identity | Yes | Yes | Yes |
| Read account counts and search users | No | Yes | Yes |
| Suspend/reactivate regular users | No | Yes | Yes |
| View published announcements | Yes | Yes | Yes |
| Create, publish, and unpublish announcements | No | Yes | Yes |
| Promote/demote an existing verified administrator account | No | No | Yes, with recent authentication |
| Manage knowledge, AI settings, maintenance | No | No | Not implemented |
| Read system health endpoint | No | No | Yes |

Signup never accepts a role. The backend does not treat a frontend role, `access_type`, URL, or hidden control as authority.

## Collections and access

Existing data remains in `users/{uid}`, with unbounded conversation and history records already separated into `conversations` and `history` subcollections. Client Firestore rules continue to allow owners to access their own records and deny client role/status changes. New server-side collection names used by the implementation are:

| Collection | Purpose | Current state |
|---|---|---|
| `users` | Existing profile and server-managed `role` / `status` | Active |
| `audit_logs` | Server-recorded status changes and initial provisioning | Writes implemented; no client access |
| `usage_metrics/{YYYY-MM-DD}` | Daily chat, source, latency, and feedback counters | Written by FastAPI after chat/feedback; no prompts or replies |
| `announcements` | Draft and published messages for the chat view | Admin API writes with audit records; public API returns published records to signed-in users |
| `feedback` | One rating per server-issued chat response | Server-only writes; administrator list omits prompts and replies |
| `otp_challenges` | Hashed, expiring signup and password-recovery challenges with separate purpose keys | Server-only reads and writes |
| `security_events` | Sensitive authentication events | Recovery code verification writes implemented; no client access |
| `extension_pairings` | Hashed, single-use five-minute codes keyed by Firebase UID | Server-only reads and writes |

`requests` counts authenticated `/api/chat` calls; `successful_ai` counts responses sourced from RAG or general Gemini guidance; `failed` counts requests that raised an unhandled chat-service error. Offline and fallback responses have separate source counters. Average latency divides the recorded latency sum by its sample count. Verified positive feedback rate divides `verified_positive_feedback` by the sum of verified positive and negative ratings in the selected UTC window. A signed, UID-bound token links each rating to one backend chat response and a Firestore create precondition prevents replay from increasing counters. This measures submitted ratings, not AI accuracy. Earlier unsigned feedback counters remain in Firestore but are excluded from this rate.

All other requested collections (knowledge documents, versions, system metrics/settings) are not added. Firestore's unmatched paths remain denied by default, including direct client access to announcements, feedback, and security events. The published-announcement query requires the composite index in `firestore.indexes.json`. No database reset or data migration is performed.

## API

| Endpoint | Access | Purpose |
|---|---|---|
| `GET /api/me` | Verified signed-in user | Current UID, server-derived role, basic profile fields |
| `GET /api/admin/overview?days=7|30|90` | Admin/superadmin | Current Firestore user counts and daily recorded usage metrics within the selected UTC window |
| `GET /api/admin/users` | Admin/superadmin | Bounded account list and current-page filtering |
| `PATCH /api/admin/users/{uid}/status` | Admin/superadmin | Suspend/reactivate regular users only; audit record written |
| `PATCH /api/superadmin/users/{uid}/role` | Superadmin with authentication within five minutes | Promote/demote an existing active, verified account; revoke its refresh tokens and audit the change |
| `GET /api/superadmin/health` | Superadmin | FastAPI and Firestore measured through successful request; other providers unverified |
| `GET /api/announcements` | Verified active user or higher | Latest 20 published announcements |
| `GET /api/admin/announcements` | Admin/superadmin | Paginated draft and published announcements |
| `GET /api/admin/feedback` | Admin/superadmin | Paginated verified ratings, source, time and account UID; no conversation content |
| `POST /api/auth/recovery/start` | Public | Start a purpose-bound EmailJS recovery code with per-email cooldown and daily limit; generic result for ineligible accounts |
| `POST /api/auth/recovery/complete` | Public, valid recovery code | Consume code once and email a Firebase password reset link through EmailJS |
| `POST /api/admin/announcements` | Admin/superadmin | Create a draft or publish an announcement; audited |
| `PATCH /api/admin/announcements/{id}/status` | Admin/superadmin | Publish or unpublish an announcement; audited |
| `POST /api/extension/pairings` | Verified active user | Issue a single-use pairing code for either Chrome extension |
| `POST /api/extension/redeem` | Pairing code | Consume the code and return a Firebase custom sign-in token for the same UID; the legacy widget also receives the public Firebase web API key |
| Existing `/api/chat`, `/api/offline-query`, `/api/feedback` | Verified active user or higher | Existing chat and offline features; chat issues a seven-day feedback token when configured, and feedback accepts that token once |

The frontend redirects the existing authenticated session to `/chat`, `/admin` or `/superadmin` using `/api/me`. Backend checks remain authoritative. Vercel's Vite static deployment serves the app entry point; verify deep-link fallback in the target Vercel project. Both Chrome clients can pair to that same account with a five-minute code and send refreshed Firebase ID tokens on chat requests. The primary side panel uses the Firebase SDK; the older widget uses Firebase's token exchange and refresh REST endpoints. Local bundled FAQ fallback remains available after connection.

The current user-list filter applies to one fetched page at a time. It is labeled that way in the dashboard; a global indexed search is still needed for large account lists.

## Authentication and EmailJS status

Firebase email/password login, Firebase verification links, remember-me persistence and refreshed Firebase tokens remain in the web client. Public registrations are forced to the regular role. EmailJS signup codes are generated and hashed by FastAPI, stored in `otp_challenges`, limited to five attempts with a 60-second resend cooldown and a 10-minute expiry. A verified challenge is bound to the new Firebase UID and marks the profile `otp_verified=true` using the Admin SDK. New profiles with incomplete OTP verification are denied by FastAPI. The login page now requests an EmailJS recovery code from FastAPI. A valid code is consumed once before FastAPI generates a Firebase reset link and sends it through EmailJS; neither the code nor the link is returned to the browser. Recovery codes allow five attempts, expire in ten minutes, and are limited to five sends per email per 24-hour window. Recovery is denied for disabled, unverified, suspended, or incomplete accounts. Administrator invitations and a recovery path for an account stranded by failed signup OTP completion remain unimplemented.

## Provisioning the first superadministrator

Use an already existing, enabled, email-verified Firebase UID whose `users/{uid}` profile exists. Run on an authorized server with Application Default Credentials:

```sh
cd backend
ASSISTFLOW_PROVISION_SUPERADMIN=CONFIRM:<uid> \
  python scripts/provision_superadmin.py <uid>
```

The script sets the Firebase `role=superadmin` claim, updates the server-managed user profile role/status and writes an audit entry. Sign out and sign in again to refresh claims. It creates no Firebase account and has no public endpoint. The claim is set before the profile update, so an interrupted operation leaves an inconsistent state that is denied until safely rerun.

## Deployment configuration

- Backend: install `backend/requirements.txt`; configure Firebase Admin Application Default Credentials or `GOOGLE_APPLICATION_CREDENTIALS` with custom-token signing capability; set the Firebase project context; retain existing Gemini/Chroma/SQLite configuration. On Render, where ADC is not provided automatically, set `FIREBASE_SERVICE_ACCOUNT_JSON` to the complete Firebase Admin service-account JSON as a secret environment variable. The backend uses it to validate ID tokens and access Firestore; without valid Firebase Admin credentials, protected requests return 503 even if `/api/health` is healthy. Never place this private JSON in the frontend, repository, or support messages. Set `OTP_HMAC_KEY`, `EXTENSION_PAIRING_HMAC_KEY`, and `FEEDBACK_HMAC_KEY` (separate keys, at least 32 random characters each), `EMAILJS_SERVICE_ID`, `EMAILJS_TEMPLATE_ID`, `EMAILJS_PUBLIC_KEY`, `EMAILJS_PASSWORD_RESET_TEMPLATE_ID`, and public `FIREBASE_WEB_API_KEY` on the backend. `EMAILJS_RECOVERY_CODE_TEMPLATE_ID` may override the signup code template; that template must clearly identify the recovery purpose. The reset-link template must include `{{reset_link}}` and send it only to `{{to_email}}`. Set `EMAILJS_PRIVATE_KEY` on the backend if the EmailJS account requires it for REST sends. Without `FEEDBACK_HMAC_KEY`, chat still works but rating controls are unavailable.
- Frontend: retain existing `VITE_FIREBASE_*` values and `VITE_BACKEND_URL`. Remove legacy `VITE_EMAILJS_*` settings after backend credentials are configured.
- Primary extension: set the same public `VITE_FIREBASE_*` values plus `VITE_BACKEND_URL` and `VITE_WEBAPP_URL` before building. Legacy widget: update its backend URL and manifest host permissions for the intended deployment.
- The primary extension build uses Vite 8 and needs Node.js 20.19+ or 22.12+. The local extension dependency audit reported zero advisories after the upgrade; no deployed extension was verified.
- Deploy updated web and extension clients with the backend feedback endpoint; older clients submit unsigned feedback and receive HTTP 422. Existing history remains readable, but old responses without a token cannot be newly rated through the verified endpoint.
- Firebase: deploy existing `firestore.rules` and `firestore.indexes.json`; no new client-write rule is required for admin operations because they use server SDK and validate permissions in FastAPI.
- Vercel/Render: set `CORS_ALLOWED_ORIGINS` to a comma-separated list of exact frontend and Chrome extension origins (`https://...`, `chrome-extension://<id>`). The default permits only local development ports 3000 and 5173; wildcard origins are ignored. Configure this before switching the deployed backend to this branch.
- No Firebase, Gemini, or EmailJS live integration was exercised in this environment.
- Firestore Emulator started successfully and accepted the updated rules syntax with a demo project. No rules behavior suite or live Firestore validation was run.

## Local verification

The password-recovery API tests use mocks for Firebase Auth and EmailJS; they cover cooldown, daily limits, wrong codes, replay, link delivery, and disabled or suspended accounts. An emulator test additionally verified one-time recovery code consumption. The recovery flow was not tested against live EmailJS/Firebase or in a browser. Earlier feedback and browser checks are described above. No live Firebase Authentication, EmailJS, Gemini, Chrome runtime, or deployed environment was tested.

## Rollback

Switch back to the branch that preceded `feat/admin-superadmin-management`. No database deletion or schema migration is required. Roll back the web app, primary extension, and backend feedback contract together; a new client cannot submit its token to the old feedback endpoint and an old client cannot submit unsigned ratings to the new endpoint. To revoke the provisioned role, an authorized operator must remove/update the custom role claim and restore the profile role consistently; inconsistent records deny access. Keep Firestore data and audit records during rollback.

## Remaining work before merge

This is an authorization foundation and partial admin shell, not completion of the requested management suite. Signup OTP completion recovery and abuse controls beyond per-email cooldown, administrator invitation and suspension APIs, final-superadmin protection for future superadmin role operations, knowledge document lifecycle and Chroma indexing, detailed retrieval/generation latency and provider usage instrumentation, reports/settings/maintenance, comprehensive security rules/indexes, audit/security monitoring, general rate limiting/request-size enforcement, and end-to-end Firebase Emulator and deployed integration verification remain outstanding. Dashboard modules not backed by implemented APIs explicitly show that they are unavailable.
