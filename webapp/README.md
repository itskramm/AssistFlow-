# AssistFlow Web Application

Standalone web version of the AssistFlow Chrome extension. This provides the same AI-assisted workplace support functionality in a responsive web interface.

## Features

- **Same process flow** as the Chrome extension
- **Side panel chat interface** with the main content area
- **Offline FAQ** support with 39 pre-loaded protocols
- **Real-time AI assistance** via the FastAPI backend
- **Auto-recovery** from offline mode
- **Dark mode** support
- **Firebase email/password login and sign-up** with email verification and sign-in links
- **Firestore profiles** with an account dropdown in the main page
- **Per-user conversation history** — complete saved chats, responses, source labels, and ratings are restored after sign-in
- **Left-side conversation history** — browse saved chats and reopen every exchange in a conversation
- **Responsive design** — works on desktop and tablets

## Quick Start

### 1. Install dependencies

```bash
npm install
```

### 2. Start the development server

```bash
npm run dev
```

The app will open at `http://localhost:3000`

### 3. Make sure the backend is running

```bash
cd ../backend
source .venv/bin/activate
python run.py
```

### 4. Configure Firebase

Create a Firebase project, register a web app, enable **Email/Password** and
**Email link (passwordless sign-in)** under Authentication → Sign-in method,
and create a Cloud Firestore database. Add
your production and local web app domains to the authorized domains list. Copy
`webapp/.env.example` to `.env.local` and set:

```bash
VITE_FIREBASE_API_KEY=your-firebase-web-api-key
VITE_FIREBASE_AUTH_DOMAIN=your-project.firebaseapp.com
VITE_FIREBASE_PROJECT_ID=your-project-id
VITE_FIREBASE_APP_ID=your-firebase-app-id
```

Deploy `firestore.rules` and `firestore.indexes.json` from the repository root
with the Firebase CLI. The app stores each profile at `users/{uid}` and nests
that user's `conversations` and `history` collections below it. See
[`docs/FIREBASE_SCHEMA.md`](../docs/FIREBASE_SCHEMA.md) for the full field
mapping and migration notes.

Firebase Auth sends account verification, password reset, and sign-in links.
The signup form stores the user's full name, phone number, birthday, and address
in the user's Firestore profile. Passwords stay in Firebase Auth. New profiles
always receive the `User` role; the public form does not offer privileged access.

The registration form validates full name characters, Philippine mobile
formats (`09XXXXXXXXX` or `+639XXXXXXXXX`), a dynamically calculated minimum
age of 18, an email-shaped username, and an 8–16
character password containing uppercase, lowercase, a number, and a special
character.

Firebase sends verification and password-reset links. Signup EmailJS codes are
generated and checked by FastAPI, then bound to the new Firebase account.
FastAPI independently enforces Firebase's verified-email claim and completed
OTP status. Configure EmailJS on the backend, not in browser variables.
Administrative APIs require backend Application Default Credentials and
Firebase ID-token validation. See
[`docs/ADMIN_ARCHITECTURE.md`](../docs/ADMIN_ARCHITECTURE.md) for the current
scope, provisioning, deployment requirements, and unfinished modules. The
Firebase web app values are public client configuration; never expose a
service-account credential in Vite variables or the browser.

## Build for Production

```bash
npm run build
```

The production build will be in the `dist/` directory.

To preview the production build:

```bash
npm run preview
```

## Architecture

```
webapp/
├── public/
│   └── favicon.svg          # App icon
├── src/
│   ├── App.jsx             # Main chat component (same logic as extension)
│   ├── main.jsx            # Entry point with layout wrapper
│   ├── index.css           # Styles (same as extension + web-specific)
│   ├── offlineFaq.js       # Local FAQ for offline mode
│   └── firebaseClient.js   # Firebase browser client and configuration check
├── index.html
├── vite.config.js
├── tailwind.config.js
└── package.json
```

## Key Differences from Extension

1. **No Chrome API dependencies** — removed all `chrome.runtime` calls
2. **Standalone layout** — split-screen design with welcome panel + chat sidebar
3. **No page context** — doesn't read ticket info from CRM pages (web-only mode)
4. **Direct usage** — no need to install as browser extension

## Offline Mode

Works exactly like the extension:

- **First failure**: 5s timeout → marks offline → serves from local FAQ
- **Subsequent queries**: Skip fetch entirely → instant FAQ response (< 1ms)
- **Auto-recovery**: Polls backend every 30s → restores online mode automatically
- **No match**: Shows clickable list of all FAQ topics

## Configuration

Backend URL is set in `src/App.jsx`:

```javascript
const BACKEND_URL = 'http://127.0.0.1:8000';
```

Change this if your backend is running on a different host/port.

For Vercel, add these environment variables in Project Settings → Environment
Variables, then redeploy:

```text
VITE_FIREBASE_API_KEY
VITE_FIREBASE_AUTH_DOMAIN
VITE_FIREBASE_PROJECT_ID
VITE_FIREBASE_APP_ID
```

## Development

- Hot reload is enabled — changes reflect immediately
- Tailwind CSS for styling with dark mode support
- React 18 with hooks
- Vite for fast build and dev server

## Deployment

The built static files can be deployed to:
- **Netlify** / **Vercel** — zero-config deployment
- **AWS S3 + CloudFront** — static hosting
- **Internal web server** — serve the `dist/` folder

Just ensure the `BACKEND_URL` points to your production backend.

## Browser Support

- Chrome 90+
- Firefox 88+
- Safari 14+
- Edge 90+
