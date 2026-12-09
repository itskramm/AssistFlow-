import { getApp, getApps, initializeApp } from 'firebase/app';
import {
  browserLocalPersistence,
  browserSessionPersistence,
  getAuth,
  setPersistence,
} from 'firebase/auth';
import { getFirestore } from 'firebase/firestore';

const firebaseConfig = {
  apiKey: import.meta.env.VITE_FIREBASE_API_KEY,
  authDomain: import.meta.env.VITE_FIREBASE_AUTH_DOMAIN,
  projectId: import.meta.env.VITE_FIREBASE_PROJECT_ID,
  appId: import.meta.env.VITE_FIREBASE_APP_ID,
};

export const isFirebaseConfigured = Object.values(firebaseConfig).every(Boolean);
const app = isFirebaseConfigured
  ? (getApps().length ? getApp() : initializeApp(firebaseConfig))
  : null;

export const auth = app ? getAuth(app) : null;
export const db = app ? getFirestore(app) : null;

export function getRememberMe() {
  try {
    return localStorage.getItem('smartops-remember-me') !== 'false';
  } catch {
    return true;
  }
}

export async function setRememberMe(value) {
  const remember = Boolean(value);
  try {
    localStorage.setItem('smartops-remember-me', String(remember));
  } catch {
    // Firebase still keeps the active user in memory if browser storage is unavailable.
  }
  if (auth) {
    await setPersistence(auth, remember ? browserLocalPersistence : browserSessionPersistence);
  }
}
