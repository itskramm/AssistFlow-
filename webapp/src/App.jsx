/**
 * App.jsx — SmartOpsSupportHub Web Application
 *
 * ChatGPT-style layout:
 *   - Home: centred greeting + input bar + suggestion chips
 *   - On first send: transitions to full-page chat (messages above, input pinned at bottom)
 *   - No sidebar — the main page IS the chat, just like ChatGPT
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import {
  createUserWithEmailAndPassword,
  getIdToken,
  onAuthStateChanged,
  signInWithEmailAndPassword,
  signOut,
  updatePassword,
} from 'firebase/auth';
import {
  addDoc,
  collection,
  doc,
  getDoc,
  getDocs,
  limit,
  orderBy,
  query,
  serverTimestamp,
  updateDoc,
  where,
} from 'firebase/firestore';
import { searchFaq, getTopicList } from './offlineFaq.js';
import { resolveApiBaseUrl } from './apiBase.js';
import { isAuthenticationFailure } from './chatFailures.js';
import AdminDashboard from './AdminDashboard.jsx';
import {
  auth,
  db,
  getRememberMe,
  isFirebaseConfigured,
  setRememberMe,
} from './firebaseClient.js';

const BACKEND_URL = resolveApiBaseUrl(import.meta.env.DEV, import.meta.env.VITE_BACKEND_URL);
const FETCH_TIMEOUT_MS = 15000;
const HEALTH_POLL_MS   = 30000;
const PROMPT_HISTORY_LIMIT = 50;
const configuredInactivityMs = Number(import.meta.env.VITE_INACTIVITY_TIMEOUT_MS);
const INACTIVITY_TIMEOUT_MS = Number.isFinite(configuredInactivityMs) && configuredInactivityMs >= 60_000
  ? Math.min(configuredInactivityMs, 24 * 60 * 60 * 1000) : 30 * 60 * 1000;
const MINIMUM_AGE = 18;
const AUTH_FAILURE_REPLY = 'Your session could not be authorized. Sign in again or contact an administrator.';

const ICON_PATHS = {
  key: 'M13 9a4 4 0 1 0-2 3.5L5 18H2v-3l7-7',
  phone: 'M4 4h4l2 4-2 2a12 12 0 0 0 6 6l2-2 4 2v4h-2A14 14 0 0 1 4 6z',
  ticket: 'M8 5H4v16h16V5h-4M8 3h8v4H8zM8 11h8m-8 4h6',
  identity: 'M3 5h18v14H3zM7 14h4m3-5h4m-4 4h4M9 8a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3z',
  globe: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM3 12h18M12 3a16 16 0 0 1 0 18 16 16 0 0 1 0-18z',
  bolt: 'm13 2-9 12h7l-1 8 10-12h-7z',
  eye: 'M2 12s4-7 10-7 10 7 10 7-4 7-10 7-10-7-10-7zM12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z',
  eyeOff: 'm3 3 18 18M10 5a10 10 0 0 1 2 0c6 0 10 7 10 7a17 17 0 0 1-3 4M6 6a18 18 0 0 0-4 6s4 7 10 7a10 10 0 0 0 5-1',
  check: 'm5 12 4 4L19 6',
  close: 'm6 6 12 12M18 6 6 18',
  retry: 'M3 10a9 9 0 1 1 2 8M3 4v6h6',
  up: 'M7 10l4-7a2 2 0 0 1 2 2v4h5a2 2 0 0 1 2 2l-1 7a2 2 0 0 1-2 2H7zm-4 0h4v10H3z',
  down: 'M7 14l4 7a2 2 0 0 0 2-2v-4h5a2 2 0 0 0 2-2l-1-7a2 2 0 0 0-2-2H7zm-4 0h4V4H3z',
  chevron: 'm6 9 6 6 6-6',
  plus: 'M12 5v14M5 12h14',
  history: 'M3 12a9 9 0 1 1 2.6 6.4M3 6v6h6m3-5v5l3 2',
  sun: 'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M19 5l-1.5 1.5m-11 11L5 19',
  moon: 'M20 15a8.5 8.5 0 0 1-11-11 8.5 8.5 0 1 0 11 11z',
  send: 'M12 19V5m-6 6 6-6 6 6',
  more: 'M5 12h1m5 0h1m5 0h1',
};

function Icon({ name, className }) {
  return (
    <svg className={className} width="16" height="16" viewBox="0 0 24 24"
      fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round"
      strokeLinejoin="round" aria-hidden="true" focusable="false">
      <path d={ICON_PATHS[name]} />
    </svg>
  );
}

const SUGGESTIONS = [
  { icon: 'key', label: 'CRM password reset',   query: 'How do I reset my CRM password?' },
  { icon: 'phone', label: 'Call quality issues',   query: 'Call quality issues on my headset' },
  { icon: 'ticket', label: 'Escalate a ticket',     query: 'How do I escalate a ticket?' },
  { icon: 'identity', label: 'Identity verification', query: 'Customer identity verification steps' },
  { icon: 'globe', label: 'VPN not connecting',    query: 'VPN disconnected, how do I reconnect?' },
  { icon: 'bolt', label: 'System running slow',   query: 'My system is running slow' },
];

function getConversationTurns(messages) {
  return messages
    .filter(message => (
      (message.sender === 'user' || message.sender === 'assistant') &&
      message.text?.trim()
    ))
    .slice(-12)
    .map(message => ({
      role: message.sender,
      content: message.text.slice(0, 1200),
    }));
}

// ---------------------------------------------------------------------------
// Inline markdown (bold only)
// ---------------------------------------------------------------------------
function parseInline(text) {
  const parts = [];
  const re = /\*\*(.*?)\*\*/g;
  let last = 0, m;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) parts.push({ bold: false, text: text.slice(last, m.index) });
    parts.push({ bold: true, text: m[1] });
    last = m.index + m[0].length;
  }
  if (last < text.length) parts.push({ bold: false, text: text.slice(last) });
  return parts.length ? parts : [{ bold: false, text }];
}

function InlineText({ text }) {
  return (
    <>
      {parseInline(text).map((p, i) =>
        p.bold ? <strong key={i}>{p.text}</strong> : <span key={i}>{p.text}</span>
      )}
    </>
  );
}

function stripBold(t) { return t.replace(/\*\*(.*?)\*\*/g, '$1'); }

function parseSteps(text) {
  const lines = text.split('\n').map(l => stripBold(l.trim())).filter(Boolean);
  const re = /^(\d+[.):]\s+|step\s+\d+[.:]\s*)/i;
  const steps = lines.filter(l => re.test(l));
  return steps.length >= 2 ? steps.map(l => l.replace(re, '').trim()) : null;
}

function isValidEmail(value) {
  return /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/i.test(value.trim());
}

async function sendSignupOtp(user, profile) {
  let response;
  try {
    const token = await getIdToken(user);
    response = await fetch(`${BACKEND_URL}/api/auth/otp/start`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
      body: JSON.stringify(profile),
    });
  } catch {
    throw new Error('Unable to reach the signup service. Please retry in a moment.');
  }
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}));
    throw new Error(detail.detail || 'Unable to send verification code.');
  }
  return response.json();
}

function isValidFullName(value) {
  return /^\p{L}+(?:[ '\u2019-]\p{L}+)*$/u.test(value.trim());
}

function isValidPhilippineMobile(value) {
  return /^(?:09\d{9}|\+639\d{9})$/.test(value.trim());
}

function getMaximumBirthDate() {
  const date = new Date();
  date.setFullYear(date.getFullYear() - MINIMUM_AGE);
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${date.getFullYear()}-${month}-${day}`;
}

function isAtLeastMinimumAge(value) {
  if (!value) return false;
  const birthday = new Date(`${value}T00:00:00`);
  if (Number.isNaN(birthday.getTime())) return false;
  const today = new Date();
  const minimumDate = new Date(today.getFullYear() - MINIMUM_AGE, today.getMonth(), today.getDate());
  return birthday <= minimumDate;
}

function getPasswordChecks(value) {
  return {
    length: value.length >= 8 && value.length <= 16,
    uppercase: /[A-Z]/.test(value),
    lowercase: /[a-z]/.test(value),
    number: /\d/.test(value),
    special: /[^A-Za-z\d]/.test(value),
  };
}

function isValidPassword(value) {
  return Object.values(getPasswordChecks(value)).every(Boolean);
}

function toIsoString(value) {
  return value?.toDate ? value.toDate().toISOString() : value || null;
}

function birthdayString(value) {
  return value?.toDate ? value.toDate().toISOString().slice(0, 10) : value || '';
}

function getPasswordStrength(value) {
  const score = Object.values(getPasswordChecks(value)).filter(Boolean).length;
  if (score === 5) return 'strong';
  if (score >= 3) return 'average';
  return 'weak';
}

function PasswordField({ id, label, value, onChange, autoComplete, placeholder, onPaste }) {
  const [visible, setVisible] = useState(false);
  return (
    <>
      <label htmlFor={id}>{label}</label>
      <div className="password-field">
        <input
          id={id}
          type={visible ? 'text' : 'password'}
          value={value}
          onChange={onChange}
          autoComplete={autoComplete}
          placeholder={placeholder}
          onPaste={onPaste}
        />
        <button
          className="password-visibility"
          type="button"
          onClick={() => setVisible(current => !current)}
          aria-label={visible ? `Hide ${label.toLowerCase()}` : `Show ${label.toLowerCase()}`}
          title={visible ? 'Hide password' : 'Show password'}
        >
          <Icon name={visible ? 'eyeOff' : 'eye'} />
        </button>
      </div>
    </>
  );
}

function PasswordRequirements({ password }) {
  const checks = getPasswordChecks(password);
  const items = [
    ['length', '8–16 characters'],
    ['uppercase', 'Uppercase letter'],
    ['lowercase', 'Lowercase letter'],
    ['number', 'Number'],
    ['special', 'Special character'],
  ];
  return (
    <div className={`password-requirements password-strength-${getPasswordStrength(password)}`}>
      <div className="password-strength-bar" aria-label={`Password strength: ${getPasswordStrength(password)}`} />
      <span className="password-strength-label">
        {password ? `Strength: ${getPasswordStrength(password)}` : 'Password requirements'}
      </span>
      <ul>
        {items.map(([key, label]) => (
          <li key={key} className={checks[key] ? 'requirement-met' : 'requirement-missing'}>
            <Icon name={checks[key] ? 'check' : 'close'} /> {label}
          </li>
        ))}
      </ul>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Offline topic list
// ---------------------------------------------------------------------------
function TopicList({ onSelect }) {
  return (
    <div className="topic-list">
      <p className="topic-list-heading">Available topics while offline:</p>
      <ul>
        {getTopicList().map((label, i) => (
          <li key={i}><button className="topic-btn" onClick={() => onSelect(label)}>{label}</button></li>
        ))}
      </ul>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Source badge
// ---------------------------------------------------------------------------
const SOURCE_LABELS = {
  'rag':           { label: 'AI · SOP',        cls: 'source-rag'     },
  'offline-cache': { label: 'Offline cache',    cls: 'source-offline' },
  'fallback':      { label: 'No connection',    cls: 'source-fallback'},
  'scope':         { label: 'Supported topics', cls: 'source-rag'     },
  'general':       { label: 'General guidance', cls: 'source-rag'     },
  'help':          { label: 'Assistant',     cls: 'source-rag'     },
};

function SourceBadge({ source }) {
  if (!source) return null;
  const { label, cls } = SOURCE_LABELS[source] || { label: source, cls: 'source-rag' };
  return <span className={`source-badge ${cls}`}>{label}</span>;
}

// ---------------------------------------------------------------------------
// Message row — ChatGPT style: user right, assistant left with avatar
// ---------------------------------------------------------------------------
function MessageRow({ message, selected, onFeedback, onRetry, onTopicSelect }) {
  const isUser      = message.sender === 'user';
  const isAssistant = message.sender === 'assistant';
  const isError     = message.source === 'fallback';
  const isTopics    = message.source === 'offline-topics';
  const steps       = isAssistant && !isTopics ? parseSteps(message.text) : null;

  if (isUser) {
    return (
      <div className="msg-row msg-user">
        <div className="msg-bubble-user">
          <InlineText text={message.text} />
        </div>
      </div>
    );
  }

  return (
    <div
      className={`msg-row msg-assistant ${selected ? 'msg-row-selected' : ''}`}
      id={message.historyId ? `history-${message.historyId}` : undefined}
    >
      {/* Avatar */}
      <div className="msg-avatar">
        <img src="/bubble-logo.png" alt="SmartOpsSupportHub" />
      </div>

      <div className="msg-body">
        <div className={`msg-bubble-assistant ${isError ? 'msg-error' : ''}`}>
          {isTopics
            ? <TopicList onSelect={onTopicSelect} />
            : steps
              ? <ol className="steps-list">{steps.map((s, i) => <li key={i}><InlineText text={s} /></li>)}</ol>
              : <p className="bubble-text"><InlineText text={message.text} /></p>
          }
        </div>

        {/* Footer: source + feedback */}
        {message.id !== 'welcome' && !isTopics && (
          <div className="msg-footer">
            <SourceBadge source={message.source} />
            {isError && onRetry && (
              <button className="retry-btn" onClick={() => onRetry(message.userText)}><Icon name="retry" /> Retry</button>
            )}
            {!isError && message.feedbackToken && message.historyId && (
              <div className="feedback-row">
                <button
                  className={`feedback-btn ${message.feedback === 'up' ? 'active-up' : ''}`}
                  onClick={() => onFeedback(message.id, 'up')}
                  disabled={message.feedback !== null}
                  aria-label="Helpful"
                ><Icon name="up" /></button>
                <button
                  className={`feedback-btn ${message.feedback === 'down' ? 'active-down' : ''}`}
                  onClick={() => onFeedback(message.id, 'down')}
                  disabled={message.feedback !== null}
                  aria-label="Not helpful"
                ><Icon name="down" /></button>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Sidebar message bubble (compact, no avatar)
// ---------------------------------------------------------------------------
function SideMessage({ message, onTopicSelect }) {
  const isUser   = message.sender === 'user';
  const isTopics = message.source === 'offline-topics';
  const steps    = !isUser && !isTopics ? parseSteps(message.text) : null;

  return (
    <div className={`side-msg-row ${isUser ? 'side-msg-user' : 'side-msg-assistant'}`}>
      <div className={`side-msg-bubble ${isUser ? 'side-bubble-user' : 'side-bubble-assistant'}`}>
        {isTopics
          ? <TopicList onSelect={onTopicSelect} />
          : steps
            ? <ol className="steps-list">{steps.map((s, i) => <li key={i}><InlineText text={s} /></li>)}</ol>
            : <p className="bubble-text"><InlineText text={message.text} /></p>
        }
      </div>
    </div>
  );
}
function TypingRow() {
  return (
    <div className="msg-row msg-assistant">
      <div className="msg-avatar">
        <img src="/bubble-logo.png" alt="SmartOpsSupportHub" />
      </div>
      <div className="msg-body">
        <div className="msg-bubble-assistant loading-bubble">
          <span className="dot" /><span className="dot" /><span className="dot" />
        </div>
      </div>
    </div>
  );
}

function LoginScreen({ authNotice = '' }) {
  const [mode, setMode] = useState('login');
  const [email, setEmail] = useState('');
  const [fullName, setFullName] = useState('');
  const [phone, setPhone] = useState('');
  const [birthday, setBirthday] = useState('');
  const [address, setAddress] = useState('');
  const [accessType, setAccessType] = useState('User');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [rememberMe, setRememberMePreference] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [otpEmail, setOtpEmail] = useState(() => {
    try { return JSON.parse(sessionStorage.getItem('assistflow-registration'))?.email || ''; } catch { return ''; }
  });
  const [otpInput, setOtpInput] = useState('');
  const [recoveryEmail, setRecoveryEmail] = useState('');
  const [recoveryChallengeId, setRecoveryChallengeId] = useState('');
  const [recoveryToken, setRecoveryToken] = useState('');
  const [newRecoveryPassword, setNewRecoveryPassword] = useState('');
  const [confirmRecoveryPassword, setConfirmRecoveryPassword] = useState('');
  const otpChallenge = useRef((() => {
    try {
      const saved = JSON.parse(sessionStorage.getItem('assistflow-registration'));
      return saved?.email && saved?.uid && saved?.challengeId ? saved : null;
    } catch { return null; }
  })());
  const isSignUp = mode === 'signup';
  const isForgotPassword = mode === 'forgot';
  const maximumBirthDate = getMaximumBirthDate();

  useEffect(() => {
    if (authNotice) setNotice(authNotice);
  }, [authNotice]);

  const handleSubmit = async (event) => {
    event.preventDefault();
    setError('');
    if (!auth || !db) {
      setError('Firebase sign-in is not ready in this deployment. Refresh the page or contact the AssistFlow administrator.');
      return;
    }
    const trimmedEmail = email.trim();

    if (!isValidEmail(trimmedEmail)) {
      setError('Enter a valid email address, including a domain such as name@example.com.');
      return;
    }
    if (isForgotPassword) {
      if (recoveryToken && !isValidPassword(newRecoveryPassword)) {
        setError('Password must be 8–16 characters and include uppercase, lowercase, number, and special character.');
        return;
      }
      if (recoveryToken && newRecoveryPassword !== confirmRecoveryPassword) {
        setError('Passwords do not match.');
        return;
      }
      setError('');
      setNotice('');
      setIsSubmitting(true);
      try {
        const route = recoveryToken ? 'password' : recoveryEmail ? 'complete' : 'start';
        const payload = recoveryToken
          ? { reset_token: recoveryToken, new_password: newRecoveryPassword }
          : recoveryEmail
            ? { email: recoveryEmail, challenge_id: recoveryChallengeId, code: otpInput.trim() }
            : { email: trimmedEmail };
        const response = await fetch(`${BACKEND_URL}/api/auth/recovery/${route}`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
        });
        if (!response.ok) {
          const detail = await response.json().catch(() => ({}));
          throw new Error(detail.detail || 'Unable to complete password recovery.');
        }
        const result = await response.json().catch(() => ({}));
        if (recoveryToken) {
          if (auth.currentUser) await signOut(auth);
          setMode('login'); setRecoveryEmail(''); setRecoveryChallengeId(''); setRecoveryToken('');
          setOtpInput(''); setNewRecoveryPassword(''); setConfirmRecoveryPassword('');
          setNotice('Password updated. Sign in with your new password.');
        } else if (recoveryEmail) {
          setRecoveryToken(result.reset_token || '');
          setOtpInput('');
          setNotice('If this account is eligible, the code was accepted. Set your new password below.');
        } else {
          setRecoveryEmail(trimmedEmail.toLowerCase());
          setRecoveryChallengeId(result.challenge_id || '');
          setOtpInput('');
          setNotice('If this account is eligible, a recovery code has been sent.');
        }
      } catch (resetError) {
        setError(resetError.message);
      } finally {
        setIsSubmitting(false);
      }
      return;
    }

    if (!password) {
      setError('Enter your password.');
      return;
    }

    if (isSignUp && !fullName.trim()) {
      setError('Enter your full name.');
      return;
    }
    if (isSignUp && !isValidFullName(fullName)) {
      setError('Full Name may contain letters, spaces, hyphens, and apostrophes only.');
      return;
    }
    if (isSignUp && !phone.trim()) {
      setError('Enter your phone number.');
      return;
    }
    if (isSignUp && !isValidPhilippineMobile(phone)) {
      setError('Enter a valid Philippine mobile number: 09XXXXXXXXX or +639XXXXXXXXX.');
      return;
    }
    if (isSignUp && !birthday) {
      setError('Enter your birthday.');
      return;
    }
    if (isSignUp && !isAtLeastMinimumAge(birthday)) {
      setError('You must be at least 18 years old to create an account.');
      return;
    }
    if (isSignUp && !address.trim()) {
      setError('Enter your address.');
      return;
    }
    if (isSignUp && !isValidPassword(password)) {
      setError('Password must be 8–16 characters and include uppercase, lowercase, number, and special character.');
      return;
    }
    if (isSignUp && password !== confirmPassword) {
      setError('Passwords do not match.');
      return;
    }

    setError('');
    setNotice('');
    setIsSubmitting(true);
    const normalizedEmail = trimmedEmail.toLowerCase();
    const currentChallenge = otpChallenge.current?.email === normalizedEmail ? otpChallenge.current : null;
    if (isSignUp || currentChallenge) {
      try {
        await setRememberMe(rememberMe);
        let user = auth.currentUser?.email?.toLowerCase() === normalizedEmail ? auth.currentUser : null;
        if (!user) {
          try {
            user = (await createUserWithEmailAndPassword(auth, trimmedEmail, password)).user;
          } catch (createError) {
            if (createError.code !== 'auth/email-already-in-use') throw createError;
            user = (await signInWithEmailAndPassword(auth, trimmedEmail, password)).user;
          }
        }
        const profile = {
          email: normalizedEmail,
          full_name: fullName.trim(),
          phone_number: phone.trim(),
          birthday,
          address: address.trim(),
          requested_access_type: accessType,
        };
        if (!currentChallenge) {
          const started = await sendSignupOtp(user, profile);
          otpChallenge.current = { email: normalizedEmail, uid: user.uid,
            challengeId: started.challenge_id, requestedAccessType: started.requested_access_type || accessType };
          sessionStorage.setItem('assistflow-registration', JSON.stringify(otpChallenge.current));
          setOtpEmail(normalizedEmail);
          setOtpInput('');
          setNotice(`A verification code was accepted for delivery to ${trimmedEmail}.`);
          return;
        }
        const registrationToken = await getIdToken(user);
        const verification = await fetch(`${BACKEND_URL}/api/auth/otp/verify`, {
          method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${registrationToken}` },
          body: JSON.stringify({ challenge_id: currentChallenge.challengeId, code: otpInput.trim() }),
        });
        if (!verification.ok) {
          const detail = await verification.json().catch(() => ({}));
          throw new Error(detail.detail || 'Unable to verify code.');
        }
        const completion = await fetch(`${BACKEND_URL}/api/auth/otp/complete`, {
          method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${registrationToken}` },
          body: JSON.stringify({ challenge_id: currentChallenge.challengeId,
            requested_access_type: currentChallenge.requestedAccessType || accessType }),
        });
        if (!completion.ok) {
          const detail = await completion.json().catch(() => ({}));
          throw new Error(detail.detail || 'Code verified; account finalization can be retried.');
        }
        await user.reload();
        await getIdToken(user, true);
        sessionStorage.removeItem('assistflow-registration');
        otpChallenge.current = null;
        setOtpEmail(''); setOtpInput('');
        await setRememberMe(rememberMe);
        await signOut(auth);
        await signInWithEmailAndPassword(auth, trimmedEmail, password);
        setNotice(currentChallenge.requestedAccessType === 'User'
          ? 'Registration complete. Your account is now verified.'
          : `Registration complete as User. Your ${currentChallenge.requestedAccessType} access request was recorded.`);
        setPassword(''); setConfirmPassword('');
      } catch (registrationError) {
        setError(registrationError.code === 'auth/too-many-requests'
          ? 'Too many attempts. Please wait and retry.' : registrationError.message || 'Registration could not be completed.');
      } finally {
        setIsSubmitting(false);
      }
      return;
    } else {
      try {
        await setRememberMe(rememberMe);
        const credential = await signInWithEmailAndPassword(auth, trimmedEmail, password);
        if (!credential.user.emailVerified) {
          const started = await sendSignupOtp(credential.user, { email: normalizedEmail, requested_access_type: 'User' });
          otpChallenge.current = { email: normalizedEmail, uid: credential.user.uid,
            challengeId: started.challenge_id, requestedAccessType: started.requested_access_type || 'User' };
          sessionStorage.setItem('assistflow-registration', JSON.stringify(otpChallenge.current));
          setOtpEmail(normalizedEmail);
          setNotice('Enter the verification code sent to your email to finish registration.');
        }
      } catch (signInError) {
        const messages = {
          'auth/too-many-requests': 'Too many sign-in attempts. Please wait and try again.',
          'auth/network-request-failed': 'Could not reach Firebase Authentication. Check your connection and try again.',
          'auth/invalid-credential': 'The email or password was not accepted.',
          'auth/user-disabled': 'This Firebase account is disabled. Contact the AssistFlow administrator.',
          'auth/operation-not-allowed': 'Email and password sign-in is not enabled for this Firebase project.',
        };
        setError(messages[signInError.code] || `Sign-in failed${signInError.code ? ` (${signInError.code})` : ''}. Please try again.`);
      } finally {
        setIsSubmitting(false);
      }
    }
    setIsSubmitting(false);
  };

  const switchMode = () => {
    setMode('login');
    setError('');
    setNotice('');
    setPassword('');
    setConfirmPassword('');
    setFullName('');
    setPhone('');
    setBirthday('');
    setAddress('');
    setRecoveryEmail('');
    setRecoveryChallengeId(''); setRecoveryToken(''); setNewRecoveryPassword(''); setConfirmRecoveryPassword('');
    setAccessType('User');
  };

  const switchTo = nextMode => {
    setMode(nextMode);
    setError('');
    setNotice('');
    setPassword('');
    setConfirmPassword('');
    setRecoveryEmail('');
    setRecoveryChallengeId(''); setRecoveryToken(''); setNewRecoveryPassword(''); setConfirmRecoveryPassword('');
  };

  return (
    <main className="login-page">
      <section className="login-card" aria-labelledby="login-title">
        <img className="login-logo" src="/bubble-logo.png" alt="SmartOpsSupportHub" />
        <p className="login-eyebrow">WORKPLACE SUPPORT</p>
        <h1 id="login-title">
          {isSignUp ? 'Create your account' : isForgotPassword ? 'Reset your password' : 'Welcome back'}
        </h1>
        <p className="login-subtitle">
          {isSignUp
            ? 'Complete every field to create a secure account.'
            : isForgotPassword
              ? recoveryEmail ? 'Enter the EmailJS code to receive a Firebase reset link.' : 'Enter your registered email to receive a recovery code.'
              : 'Sign in to access SmartOpsSupportHub.'}
        </p>

        {!isFirebaseConfigured ? (
          <p className="login-error" role="alert">
            Firebase is not configured. Add the VITE_FIREBASE_API_KEY,
            VITE_FIREBASE_AUTH_DOMAIN, VITE_FIREBASE_PROJECT_ID, and
            VITE_FIREBASE_APP_ID environment variables.
          </p>
        ) : (
          <form className="login-form" onSubmit={handleSubmit}>
            {isSignUp && (
              <>
                <label htmlFor="login-full-name">Full name</label>
                <input
                  id="login-full-name"
                  type="text"
                  value={fullName}
                  onChange={event => setFullName(event.target.value)}
                  autoComplete="name"
                  placeholder="Your full name"
                  autoFocus
                />
                {fullName && !isValidFullName(fullName) && (
                  <p className="login-field-warning" role="alert">
                    Use letters, spaces, hyphens, or apostrophes only.
                  </p>
                )}
                <label htmlFor="login-phone">Phone number</label>
                <input
                  id="login-phone"
                  type="text"
                  value={phone}
                  onChange={event => setPhone(event.target.value)}
                  inputMode="tel"
                  autoComplete="tel"
                  spellCheck="false"
                  placeholder="09171234567 or +639171234567"
                />
                {phone && !isValidPhilippineMobile(phone) && (
                  <p className="login-field-warning" role="alert">
                    Use 09XXXXXXXXX or +639XXXXXXXXX.
                  </p>
                )}
                <label htmlFor="login-birthday">Birthday</label>
                <input
                  id="login-birthday"
                  type="date"
                  value={birthday}
                  onChange={event => setBirthday(event.target.value)}
                  autoComplete="bday"
                  max={maximumBirthDate}
                />
                <p className="login-field-hint">You must be at least 18 years old.</p>
                <label htmlFor="login-address">Address</label>
                <textarea
                  id="login-address"
                  value={address}
                  onChange={event => setAddress(event.target.value)}
                  autoComplete="street-address"
                  placeholder="Your address"
                  rows="3"
                />
                <label htmlFor="login-access-type">Access type</label>
                <select id="login-access-type" value={accessType} disabled={!!otpChallenge.current} onChange={event => {
                  setAccessType(event.target.value);
                  setError('');
                }}>
                  <option value="User">User</option>
                  <option value="Admin">Admin (access request)</option>
                  <option value="Super Admin">Super Admin (access request)</option>
                </select>
                {accessType !== 'User' && <p className="login-field-hint">Your account will be created as a User. The requested access level requires approval by an authorized administrator.</p>}
              </>
            )}
            <label htmlFor="login-email">{isSignUp ? 'Username / email address' : 'Username / email address'}</label>
            <input
              id="login-email"
              type="email"
              value={email}
              disabled={isForgotPassword && !!recoveryEmail}
              onChange={event => {
                const nextEmail = event.target.value;
                setEmail(nextEmail);
              }}
              autoComplete="email"
              placeholder="you@company.com"
              autoFocus={!isSignUp}
            />
            {isForgotPassword && recoveryEmail && !recoveryToken && <>
              <label htmlFor="recovery-otp">Recovery code</label>
              <input id="recovery-otp" type="text" inputMode="numeric" autoComplete="one-time-code"
                pattern="[0-9]{6}" maxLength="6" required autoFocus
                value={otpInput} onChange={event => setOtpInput(event.target.value.replace(/\D/g, '').slice(0, 6))}
                placeholder="6-digit code" />
              <p className="login-field-hint">The code expires in 15 minutes.</p>
              <button className="login-email-action" type="button" disabled={isSubmitting}
                onClick={async () => {
                  setError(''); setIsSubmitting(true);
                  try {
                    const response = await fetch(`${BACKEND_URL}/api/auth/recovery/start`, {
                      method: 'POST', headers: { 'Content-Type': 'application/json' },
                      body: JSON.stringify({ email: recoveryEmail }),
                    });
                    if (!response.ok) {
                      const detail = await response.json().catch(() => ({}));
                      throw new Error(detail.detail || 'Unable to resend recovery code.');
                    }
                    const result = await response.json().catch(() => ({}));
                    setRecoveryChallengeId(result.challenge_id || '');
                    setOtpInput(''); setNotice('If this account is eligible, a new code has been sent.');
                  } catch (resetError) { setError(resetError.message); }
                  finally { setIsSubmitting(false); }
                }}>Resend recovery code</button>
            </>}
            {isForgotPassword && recoveryToken && <>
              <PasswordField id="new-recovery-password" label="New password" value={newRecoveryPassword}
                onChange={event => setNewRecoveryPassword(event.target.value)} autoComplete="new-password"
                placeholder="Enter your new password" />
              <PasswordRequirements password={newRecoveryPassword} />
              <PasswordField id="confirm-recovery-password" label="Confirm new password" value={confirmRecoveryPassword}
                onChange={event => setConfirmRecoveryPassword(event.target.value)} autoComplete="new-password"
                placeholder="Re-enter your new password" />
            </>}
            {!isForgotPassword && (
              <>
                <PasswordField
                  id="login-password"
                  label="Password"
                  value={password}
                  onChange={event => setPassword(event.target.value)}
                  autoComplete={isSignUp ? 'new-password' : 'current-password'}
                  placeholder="Enter your password"
                />
                {isSignUp && <PasswordRequirements password={password} />}
                {isSignUp && (
                  <>
                    <PasswordField
                      id="login-confirm-password"
                      label="Confirm password"
                      value={confirmPassword}
                      onChange={event => setConfirmPassword(event.target.value)}
                      autoComplete="new-password"
                      placeholder="Re-enter your password"
                      onPaste={event => event.preventDefault()}
                    />
                    {confirmPassword && confirmPassword !== password && (
                      <p className="login-field-warning" role="alert">Passwords do not match.</p>
                    )}
                    <p className="login-field-hint">For security, confirmation must be typed manually.</p>
                  </>
                )}
              </>
            )}
            {!isForgotPassword && otpChallenge.current && otpEmail === email.trim().toLowerCase() && (
              <>
                <label htmlFor="signup-otp">Email verification code</label>
                <input
                  id="signup-otp"
                  type="text"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  pattern="[0-9]{6}"
                  maxLength="6"
                  value={otpInput}
                  onChange={event => setOtpInput(event.target.value.replace(/\D/g, '').slice(0, 6))}
                  placeholder="6-digit code"
                />
                <p className="login-field-hint">The code expires in 15 minutes. Enter it here to complete registration verification.</p>
                <button
                  className="login-email-action"
                  type="button"
                  disabled={isSubmitting}
                  onClick={async () => {
                    setError('');
                    setIsSubmitting(true);
                    try {
                      const user = auth.currentUser;
                      if (!user || user.email?.toLowerCase() !== email.trim().toLowerCase()) {
                        throw new Error('Sign in with this account to request another verification code.');
                      }
                      const started = await sendSignupOtp(user, {
                        email: email.trim().toLowerCase(),
                        requested_access_type: otpChallenge.current?.requestedAccessType || accessType,
                      });
                      otpChallenge.current = { email: email.trim().toLowerCase(), uid: user.uid,
                        challengeId: started.challenge_id,
                        requestedAccessType: started.requested_access_type || otpChallenge.current?.requestedAccessType || accessType };
                      sessionStorage.setItem('assistflow-registration', JSON.stringify(otpChallenge.current));
                      setOtpInput('');
                      setNotice(`A new verification code was accepted for delivery to ${email.trim()}.`);
                    } catch (otpError) {
                      setError(otpError.message);
                    } finally {
                      setIsSubmitting(false);
                    }
                  }}
                >
                  Resend verification code
                </button>
              </>
            )}
            {error && <p className="login-error" role="alert">{error}</p>}
            {notice && <p className="login-notice" role="status">{notice}</p>}
            <button className="login-submit" type="submit" disabled={isSubmitting}>
              {isSubmitting ? 'Please wait…' : isForgotPassword ? (recoveryToken ? 'Update password' : recoveryEmail ? 'Verify code' : 'Send recovery code') : otpChallenge.current && otpEmail === email.trim().toLowerCase() ? 'Verify code & finish registration' : isSignUp ? 'Create account & send verification code' : 'Sign in'}
            </button>
            {!isSignUp && !isForgotPassword && (
              <>
                <label className="remember-me">
                  <input
                    type="checkbox"
                    checked={rememberMe}
                    onChange={event => setRememberMePreference(event.target.checked)}
                  />
                  Remember me
                </label>
              </>
            )}
            <p className="login-switch">
              {isForgotPassword ? (
                <button type="button" onClick={switchMode}>Back to sign in</button>
              ) : (
                <>
                  {!isSignUp && (
                    <button type="button" onClick={() => switchTo('forgot')}>Forgot password?</button>
                  )}
                  {' '}
                  {isSignUp ? 'Already have an account?' : 'Need an account?'}{' '}
                  <button type="button" onClick={isSignUp ? switchMode : () => switchTo('signup')}>
                    {isSignUp ? 'Sign in' : 'Create one'}
                  </button>
                </>
              )}
            </p>
          </form>
        )}
      </section>
    </main>
  );
}

function PasswordResetScreen({ onComplete }) {
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [completed, setCompleted] = useState(false);

  const handleSubmit = async event => {
    event.preventDefault();
    if (!isValidPassword(password)) {
      setError('Password must be 8–16 characters and include uppercase, lowercase, number, and special character.');
      return;
    }
    if (password !== confirmPassword) {
      setError('Passwords do not match.');
      return;
    }
    setError('');
    setIsSubmitting(true);
    try {
      if (!auth?.currentUser) throw new Error('Please sign in again before changing your password.');
      await updatePassword(auth.currentUser, password);
      setNotice('Password reset successfully. Please sign in again.');
      setCompleted(true);
      await signOut(auth);
    } catch (updateError) {
      setError(updateError.code === 'auth/requires-recent-login'
        ? 'For security, sign in again before changing your password.'
        : updateError.message);
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <main className="login-page">
      <section className="login-card" aria-labelledby="reset-password-title">
        <img className="login-logo" src="/bubble-logo.png" alt="SmartOpsSupportHub" />
        <p className="login-eyebrow">ACCOUNT SECURITY</p>
        <h1 id="reset-password-title">Reset password</h1>
        {completed ? (
          <>
            <p className="login-notice" role="status">{notice}</p>
            <button className="login-submit" type="button" onClick={onComplete}>Return to login</button>
          </>
        ) : (
          <form className="login-form" onSubmit={handleSubmit}>
            <p className="login-subtitle">Choose a new password for your account.</p>
            <PasswordField
              id="reset-password"
              label="New password"
              value={password}
              onChange={event => setPassword(event.target.value)}
              autoComplete="new-password"
              placeholder="Enter a new password"
            />
            <PasswordRequirements password={password} />
            <PasswordField
              id="reset-confirm-password"
              label="Confirm new password"
              value={confirmPassword}
              onChange={event => setConfirmPassword(event.target.value)}
              autoComplete="new-password"
              placeholder="Re-enter the new password"
              onPaste={event => event.preventDefault()}
            />
            {error && <p className="login-error" role="alert">{error}</p>}
            <button className="login-submit" type="submit" disabled={isSubmitting}>
              {isSubmitting ? 'Saving…' : 'Save new password'}
            </button>
          </form>
        )}
      </section>
    </main>
  );
}

function AccountMenu({ profile, email, onLogout, onResetPassword, onPairExtension }) {
  const [pairingCode, setPairingCode] = useState('');
  const [pairingError, setPairingError] = useState('');
  const [pairingBusy, setPairingBusy] = useState(false);
  const [isOpen, setIsOpen] = useState(false);
  const displayName = profile?.full_name || email?.split('@')[0] || 'Account';
  const initials = displayName
    .split(/\s+/)
    .map(part => part[0])
    .join('')
    .slice(0, 2)
    .toUpperCase();

  return (
    <div className="account-menu">
      <button
        className="account-button"
        type="button"
        onClick={() => setIsOpen(open => !open)}
        aria-expanded={isOpen}
        aria-haspopup="menu"
      >
        <span className="account-avatar">{initials}</span>
        <span className="account-button-name">{displayName}</span>
        <Icon name="chevron" className="account-chevron" />
      </button>
      {isOpen && (
        <div className="account-dropdown" role="menu">
          <div className="account-dropdown-header">
            <span className="account-avatar account-avatar-large">{initials}</span>
            <div>
              <strong>{displayName}</strong>
              <span>{email}</span>
            </div>
          </div>
          <div className="account-profile-row">
            <span>Access type</span>
            <span>{profile?.role || profile?.access_type || 'User'}</span>
          </div>
          <div className="account-profile-row">
            <span>Phone</span>
            <span>{profile?.phone_number || 'Not provided'}</span>
          </div>
          <div className="account-profile-row">
            <span>Birthday</span>
            <span>{profile?.birthday || 'Not provided'}</span>
          </div>
          <div className="account-profile-row">
            <span>Address</span>
            <span>{profile?.address || 'Not provided'}</span>
          </div>
          <button className="account-reset" type="button" onClick={onResetPassword} role="menuitem">
            Reset password
          </button>
          <button className="account-reset" type="button" role="menuitem" disabled={pairingBusy}
            onClick={async () => {
              setPairingBusy(true);
              setPairingError('');
              try {
                const result = await onPairExtension();
                setPairingCode(result.code);
              } catch (error) { setPairingError(error.message); }
              finally { setPairingBusy(false); }
            }}>
            Connect Chrome extension
          </button>
          {pairingCode && <p role="status">Enter this code in the extension within five minutes: <strong>{pairingCode}</strong></p>}
          {pairingError && <p role="alert">{pairingError}</p>}
          <button className="account-signout" type="button" onClick={onLogout} role="menuitem">
            Sign out
          </button>
        </div>
      )}
    </div>
  );
}

function HistoryPanel({ items, isOpen, selectedId, onSelect, onNewChat }) {
  return (
    <aside className={`history-panel ${isOpen ? 'history-open' : 'history-closed'}`}>
      <div className="history-header">
        <div>
          <p className="history-title">Conversation history</p>
          <span className="history-subtitle">Your saved chats</span>
        </div>
        <button
          className="history-new-btn"
          type="button"
          onClick={onNewChat}
          title="Start a new chat"
        >
          <Icon name="plus" />
        </button>
      </div>

      {items.length === 0 ? (
        <div className="history-empty">
          <Icon name="history" className="history-empty-icon" />
          <p>Your saved prompts will appear here.</p>
        </div>
      ) : (
        <div className="history-list">
          {items.map(item => (
            <button
              key={item.id}
              className={`history-item ${selectedId === item.id ? 'history-item-active' : ''}`}
              type="button"
              onClick={() => onSelect(item.id)}
              title={item.title}
            >
              <span className="history-item-prompt">{item.title}</span>
              <time dateTime={item.createdAt}>{formatHistoryDate(item.createdAt)}</time>
            </button>
          ))}
        </div>
      )}
    </aside>
  );
}

function formatHistoryDate(value) {
  if (!value) return 'Saved prompt';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return 'Saved prompt';
  return date.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

// ---------------------------------------------------------------------------
// Main App
// ---------------------------------------------------------------------------
export default function App() {
  const [session, setSession] = useState(null);
  const [authLoading, setAuthLoading] = useState(true);
  const [passwordResetMode, setPasswordResetMode] = useState(false);
  const [authNotice, setAuthNotice] = useState('');
  const [profile, setProfile] = useState(null);
  const [feedbackError, setFeedbackError] = useState('');
  const [announcements, setAnnouncements] = useState([]);
  const [accountRole, setAccountRole] = useState(null);
  const [messages,   setMessages]   = useState([]);
  const [sideMessages, setSideMessages] = useState([]);
  const [sideInput,  setSideInput]  = useState('');
  const [sideLoading, setSideLoading] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(true);
  const [conversations, setConversations] = useState([]);
  const [activeConversationId, setActiveConversationId] = useState(null);
  const [selectedHistoryId, setSelectedHistoryId] = useState(null);
  const [input,      setInput]      = useState('');
  const [status,     setStatus]     = useState('Online');
  const [isLoading,  setIsLoading]  = useState(false);
  const [chatMode,   setChatMode]   = useState(false);
  const [darkMode,   setDarkMode]   = useState(() => {
    try {
      const s = localStorage.getItem('smartops-dark');
      if (s !== null) return s === 'true';
    } catch { /**/ }
    return window.matchMedia('(prefers-color-scheme: dark)').matches;
  });

  const chatEndRef  = useRef(null);
  const sideEndRef  = useRef(null);
  const inputRef    = useRef(null);
  const sideInputRef = useRef(null);
  const isOffline   = useRef(false);
  const chatRequestVersion = useRef(0);
  const historyLoadVersion = useRef(0);
  const pendingConversationRef = useRef(null);

  useEffect(() => {
    if (!auth || !db) {
      setAuthLoading(false);
      return undefined;
    }

    let active = true;
    let unsubscribe = () => {};
    let initialAuthState = true;
    const initializeAuth = async () => {
      await setRememberMe(getRememberMe());

      if (!active) return;
      unsubscribe = onAuthStateChanged(auth, async nextUser => {
        if (!nextUser) {
          initialAuthState = false;
          setSession(null);
          setAccountRole(null);
          setAuthLoading(false);
          return;
        }
        if (nextUser && !nextUser.emailVerified) {
          setSession(null);
          setAuthLoading(false);
          initialAuthState = false;
          return;
        }
        const restoringSession = initialAuthState;
        initialAuthState = false;
        try {
          const token = await getIdToken(nextUser, true);
          let response;
          try {
            response = await fetch(`${BACKEND_URL}/api/me`, { headers: { Authorization: `Bearer ${token}` } });
          } catch {
            if (!active || auth.currentUser?.uid !== nextUser.uid) return;
            let cached;
            try { cached = JSON.parse(localStorage.getItem('assistflow-offline-auth')); } catch { cached = null; }
            if (cached?.uid === nextUser.uid && cached.role === 'user' && cached.expiresAt > Date.now()) {
              setAccountRole('user');
              setSession(nextUser);
            } else {
              setAccountRole(null);
              setSession(null);
              setAuthNotice('Unable to verify this account while offline. Reconnect to continue.');
            }
            return;
          }
          if (response.status === 403) {
            const detail = await response.clone().json().catch(() => ({}));
            if (detail.detail === 'Registration verification is incomplete') {
              let registration;
              try { registration = JSON.parse(sessionStorage.getItem('assistflow-registration')); } catch { registration = null; }
              if (registration?.uid === nextUser.uid && registration.challengeId) {
                const completed = await fetch(`${BACKEND_URL}/api/auth/otp/complete`, {
                  method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
                  body: JSON.stringify({ challenge_id: registration.challengeId,
                    requested_access_type: registration.requestedAccessType || 'User' }),
                });
                if (completed.ok) {
                  await nextUser.reload();
                  const refreshed = await getIdToken(nextUser, true);
                  response = await fetch(`${BACKEND_URL}/api/me`, { headers: { Authorization: `Bearer ${refreshed}` } });
                  sessionStorage.removeItem('assistflow-registration');
                }
              }
            }
          }
          if (!response.ok) {
            const authorizationError = new Error('Your account is not authorized to use AssistFlow.');
            authorizationError.status = response.status;
            throw authorizationError;
          }
          const identity = await response.json();
          if (!active || auth.currentUser?.uid !== nextUser.uid) return;
          if (identity.role === 'user') {
            localStorage.setItem('assistflow-offline-auth', JSON.stringify({
              uid: nextUser.uid, role: 'user', expiresAt: Date.now() + 30 * 60 * 1000,
            }));
          } else {
            localStorage.removeItem('assistflow-offline-auth');
          }
          const destination = identity.role === 'superadmin' ? '/superadmin'
            : identity.role === 'admin' ? '/admin' : '/chat';
          setAccountRole(identity.role);
          setSession(nextUser);
          if (window.location.pathname !== destination && !(restoringSession && window.location.pathname === '/chat') &&
              (window.location.pathname === '/' || ['/admin', '/superadmin', '/chat'].includes(window.location.pathname))) {
            window.history.replaceState({}, '', destination);
          }
        } catch (authorizationError) {
          if (!active || auth.currentUser?.uid !== nextUser.uid) return;
          if (authorizationError.status === 401 || authorizationError.status === 403) {
            localStorage.removeItem('assistflow-offline-auth');
          }
          setAuthNotice(authorizationError.message || 'Unable to verify account permissions.');
          setAccountRole(null);
          setSession(null);
          await signOut(auth).catch(() => {});
        } finally {
          setAuthLoading(false);
        }
      });
    };

    initializeAuth().catch(() => {
      if (active) {
        setAuthNotice('Unable to connect to Firebase Authentication. Check the Firebase configuration and try again.');
        setAuthLoading(false);
      }
    });
    return () => {
      active = false;
      unsubscribe();
    };
  }, []);

  useEffect(() => {
    if (!db || !session) {
      setProfile(null);
      return undefined;
    }

    let active = true;
    getDoc(doc(db, 'users', session.uid)).then(snapshot => {
      if (active) {
        const data = snapshot.exists() ? snapshot.data() : null;
        setProfile(data ? { ...data, birthday: birthdayString(data.birthday) } : null);
      }
    }).catch(error => console.error('Unable to load profile:', error));

    return () => { active = false; };
  }, [session]);

  useEffect(() => {
    if (!session?.uid) return undefined;
    let active = true;
    let lastSignal = 0;
    const sendActivity = async sessionStart => {
      if (!active || auth.currentUser?.uid !== session.uid || !navigator.onLine || document.visibilityState !== 'visible') return;
      if (!sessionStart && Date.now() - lastSignal < 5 * 60 * 1000) return;
      lastSignal = Date.now();
      try {
        const token = await getIdToken(session);
        await fetch(`${BACKEND_URL}/api/activity`, {
          method: 'POST',
          headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
          body: JSON.stringify({ session_start: sessionStart }),
          signal: AbortSignal.timeout(5000),
        });
      } catch {
        // Activity telemetry is best-effort and never blocks chat or sign-in.
      }
    };
    void sendActivity(true);
    const interval = window.setInterval(() => void sendActivity(false), 5 * 60 * 1000);
    const onFocus = () => void sendActivity(false);
    window.addEventListener('focus', onFocus);
    window.addEventListener('online', onFocus);
    document.addEventListener('visibilitychange', onFocus);
    return () => {
      active = false;
      window.clearInterval(interval);
      window.removeEventListener('focus', onFocus);
      window.removeEventListener('online', onFocus);
      document.removeEventListener('visibilitychange', onFocus);
    };
  }, [session?.uid]);

  useEffect(() => {
    if (!session) return undefined;

    let timeoutId;
    const resetInactivityTimer = () => {
      window.clearTimeout(timeoutId);
      timeoutId = window.setTimeout(() => {
        setPasswordResetMode(false);
        if (auth) void signOut(auth);
      }, INACTIVITY_TIMEOUT_MS);
    };
    const activityEvents = ['pointerdown', 'keydown', 'mousemove', 'touchstart', 'scroll'];
    activityEvents.forEach(event => window.addEventListener(event, resetInactivityTimer, { passive: true }));
    resetInactivityTimer();

    return () => {
      window.clearTimeout(timeoutId);
      activityEvents.forEach(event => window.removeEventListener(event, resetInactivityTimer));
    };
  }, [session]);

  const promptHistoryRowsToMessages = useCallback((rows) => (
    rows
      .flatMap(row => ([
        {
          id: `${row.id}:user`,
          sender: 'user',
          text: row.prompt,
          feedback: null,
          source: null,
          historyId: row.id,
          createdAt: row.created_at,
        },
        {
          id: `${row.id}:assistant`,
          sender: 'assistant',
          text: row.response,
          feedback: row.rating === 1 ? 'up' : row.rating === 2 ? 'down' : null,
          source: row.source || 'rag',
          latency_ms: row.latency_ms,
          userText: row.prompt,
          historyId: row.id,
          feedbackToken: row.feedback_token || null,
          createdAt: row.created_at,
        },
      ]))
  ), []);

  const loadConversation = useCallback(async (conversationId, shouldScroll = false) => {
    const userId = session?.uid;
    if (!db || !userId || !conversationId) return;
    const loadVersion = ++historyLoadVersion.current;

    let rows;
    try {
      const historyQuery = query(
        collection(db, 'users', userId, 'history'),
        where('conversation_id', '==', conversationId),
        where('channel', '==', 'main'),
        orderBy('created_at', 'asc'),
      );
      const snapshot = await getDocs(historyQuery);
      rows = snapshot.docs.map(item => ({
        id: item.id,
        ...item.data(),
        created_at: toIsoString(item.data().created_at),
      }));
    } catch (error) {
      console.error('Unable to load conversation:', error);
      return;
    }
    if (
      loadVersion !== historyLoadVersion.current
      || session?.uid !== userId
    ) {
      return;
    }

    setMessages(promptHistoryRowsToMessages(rows || []));
    setActiveConversationId(conversationId);
    setSelectedHistoryId(conversationId);
    setChatMode((rows || []).length > 0);

    if (shouldScroll) {
      requestAnimationFrame(() => chatEndRef.current?.scrollIntoView({ behavior: 'smooth' }));
    }
  }, [promptHistoryRowsToMessages, session?.uid]);

  // Clear the previous user's chat immediately on account changes and
  // invalidate any history request that is still in flight.
  useEffect(() => {
    historyLoadVersion.current += 1;
    chatRequestVersion.current += 1;
    setMessages([]);
    setSideMessages([]);
    setChatMode(false);
    setConversations([]);
    setActiveConversationId(null);
    setSelectedHistoryId(null);
  }, [session?.uid]);

  // Restore this user's conversation list and most recent conversation.
  useEffect(() => {
    const userId = session?.uid;
    if (!db || !userId) {
      setMessages([]);
      setSideMessages([]);
      setChatMode(false);
      setConversations([]);
      setActiveConversationId(null);
      setSelectedHistoryId(null);
      return undefined;
    }

    let active = true;
    const conversationsQuery = query(
      collection(db, 'users', userId, 'conversations'),
      where('channel', '==', 'main'),
      orderBy('updated_at', 'desc'),
      limit(PROMPT_HISTORY_LIMIT),
    );
    getDocs(conversationsQuery).then(async snapshot => {
        if (!active) return;
        const conversationRows = snapshot.docs.map(item => {
          const data = item.data();
          return {
            id: item.id,
            ...data,
            created_at: toIsoString(data.created_at),
            updated_at: toIsoString(data.updated_at),
          };
        });
        setConversations(conversationRows);
        const latestConversation = conversationRows[0];
        if (latestConversation) {
          await loadConversation(latestConversation.id);
        } else {
          setMessages([]);
          setChatMode(false);
        }
      }).catch(error => console.error('Unable to load conversation history:', error));

    return () => { active = false; };
  }, [loadConversation, session?.uid]);

  const savePromptHistory = useCallback(async ({
    prompt,
    response,
    source,
    latencyMs,
    feedbackToken = null,
    channel = 'main',
    conversationId = null,
  }) => {
    if (!db || !session?.uid) return null;

    try {
      const historyRef = await addDoc(collection(db, 'users', session.uid, 'history'), {
        conversation_id: conversationId,
        prompt,
        response,
        source,
        latency_ms: latencyMs ?? null,
        ...(feedbackToken ? { feedback_token: feedbackToken } : {}),
        channel,
        created_at: serverTimestamp(),
      });
      const createdAt = new Date().toISOString();

      if (conversationId && channel === 'main') {
        const updatedAt = createdAt;
        setConversations(prev => prev.map(conversation => (
          conversation.id === conversationId
            ? { ...conversation, updated_at: updatedAt }
            : conversation
        )));
        await updateDoc(doc(db, 'users', session.uid, 'conversations', conversationId), {
          updated_at: serverTimestamp(),
        });
      }

      return { id: historyRef.id, created_at: createdAt };
    } catch (error) {
      console.error('Unable to save prompt history:', error);
      return null;
    }
  }, [session]);

  const createConversation = useCallback(async (title, requestVersion) => {
    if (!db || !session?.uid) return null;

    const now = new Date().toISOString();
    let conversationRef;
    try {
      conversationRef = await addDoc(collection(db, 'users', session.uid, 'conversations'), {
        title: title.slice(0, 80),
        channel: 'main',
        created_at: serverTimestamp(),
        updated_at: serverTimestamp(),
      });
    } catch (error) {
      console.error('Unable to create conversation:', error);
      return null;
    }

    if (requestVersion !== chatRequestVersion.current) return null;

    const data = {
      id: conversationRef.id,
      title: title.slice(0, 80),
      channel: 'main',
      created_at: now,
      updated_at: now,
    };
    setConversations(prev => [data, ...prev]);
    setActiveConversationId(data.id);
    setSelectedHistoryId(data.id);
    return data.id;
  }, [session]);

  const ensureConversation = useCallback((title, requestVersion = chatRequestVersion.current) => {
    if (activeConversationId) return Promise.resolve(activeConversationId);

    const pending = pendingConversationRef.current;
    if (pending?.requestVersion === requestVersion) return pending.promise;

    const promise = createConversation(title, requestVersion);
    pendingConversationRef.current = { requestVersion, promise };
    const clearPending = () => {
      if (pendingConversationRef.current?.promise === promise) {
        pendingConversationRef.current = null;
      }
    };
    void promise.then(clearPending, clearPending);
    return promise;
  }, [activeConversationId, createConversation]);

  const persistPromptHistoryInBackground = useCallback(({
    prompt,
    response,
    source,
    latencyMs,
    feedbackToken = null,
    channel = 'main',
    conversationId = null,
    conversationPromise = null,
    requestVersion = chatRequestVersion.current,
    messageId,
    updateMessages,
  }) => {
    const persist = async () => {
      const resolvedConversationId = conversationPromise
        ? await conversationPromise
        : conversationId;
      if (requestVersion !== chatRequestVersion.current) return;

      const history = await savePromptHistory({
        prompt,
        response,
        source,
        latencyMs,
        feedbackToken,
        channel,
        conversationId: resolvedConversationId,
      });
      if (!history || requestVersion !== chatRequestVersion.current) return;

      updateMessages(previous => previous.map(message => (
        message.id === messageId
          ? { ...message, historyId: history.id, createdAt: history.created_at }
          : message
      )));
    };

    void persist().catch(error => console.error('Unable to save prompt history:', error));
  }, [savePromptHistory]);

  const handleLogout = useCallback(async () => {
    historyLoadVersion.current += 1;
    chatRequestVersion.current += 1;
    pendingConversationRef.current = null;
    localStorage.removeItem('assistflow-offline-auth');
    if (auth) await signOut(auth);
    setMessages([]);
    setFeedbackError('');
    setSideMessages([]);
    setChatMode(false);
    setSidebarOpen(false);
    setConversations([]);
    setActiveConversationId(null);
    setSelectedHistoryId(null);
  }, []);

  const authHeaders = useCallback(() => (
    session ? getIdToken(session).then(token => ({ Authorization: `Bearer ${token}` })) : Promise.resolve({})
  ), [session]);

  useEffect(() => {
    if (!session) { setAnnouncements([]); return; }
    let active = true;
    authHeaders().then(headers => fetch(`${BACKEND_URL}/api/announcements`, { headers }))
      .then(response => response.ok ? response.json() : Promise.reject(new Error('Announcements unavailable')))
      .then(data => { if (active) setAnnouncements(data.items || []); })
      .catch(() => { if (active) setAnnouncements([]); });
    return () => { active = false; };
  }, [session, authHeaders]);

  const createExtensionPairing = useCallback(async () => {
    const token = await getIdToken(session, true);
    const response = await fetch(`${BACKEND_URL}/api/extension/pairings`, {
      method: 'POST', headers: { Authorization: `Bearer ${token}` },
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.detail || 'Unable to create pairing code.');
    return body;
  }, [session]);

  useEffect(() => {
    document.documentElement.classList.toggle('dark', darkMode);
    try { localStorage.setItem('smartops-dark', String(darkMode)); } catch { /**/ }
  }, [darkMode]);

  // Health poll when offline
  useEffect(() => {
    let timer = null;
    const probe = async () => {
      if (!isOffline.current) return;
      try {
        const res = await fetch(`${BACKEND_URL}/api/health`, { signal: AbortSignal.timeout(3000) });
        if (res.ok) { isOffline.current = false; setStatus('Online'); }
      } catch { /**/ }
      finally { if (isOffline.current) timer = setTimeout(probe, HEALTH_POLL_MS); }
    };
    if (status === 'Offline') timer = setTimeout(probe, HEALTH_POLL_MS);
    return () => clearTimeout(timer);
  }, [status]);

  // Auto-scroll on new messages
  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, isLoading]);

  // Auto-scroll sidebar
  useEffect(() => {
    sideEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [sideMessages, sideLoading]);

  // Focus side input when sidebar opens
  useEffect(() => {
    if (sidebarOpen) setTimeout(() => sideInputRef.current?.focus(), 150);
  }, [sidebarOpen]);

  // Focus input when switching to chat mode
  useEffect(() => {
    if (chatMode) inputRef.current?.focus();
  }, [chatMode]);

  const sendMessage = useCallback(async (text) => {
    const trimmed = (text || '').trim();
    if (!trimmed || isLoading) return;

    const conversation = getConversationTurns(messages);
    const requestVersion = chatRequestVersion.current;
    const conversationPromise = ensureConversation(trimmed, requestVersion).catch(error => {
      console.error('Unable to create conversation:', error);
      return null;
    });

    // Switch to chat view on first message
    if (!chatMode) setChatMode(true);

    const userMsg = {
      id: Date.now(), sender: 'user',
      text: trimmed, feedback: null, source: null,
    };
    setMessages(prev => [...prev, userMsg]);
    setInput('');
    setIsLoading(true);

    // Offline fast path
    if (isOffline.current) {
      const { answer, matched } = searchFaq(trimmed);
      if (requestVersion !== chatRequestVersion.current) return;
      const assistantMessageId = Date.now() + 1;
      setMessages(prev => [...prev, {
        id: assistantMessageId, sender: 'assistant',
        text: matched ? answer : '', feedback: null,
        source: matched ? 'offline-cache' : 'offline-topics',
        userText: trimmed,
      }]);
      persistPromptHistoryInBackground({
        prompt: trimmed,
        response: matched ? answer : '',
        source: matched ? 'offline-cache' : 'offline-topics',
        conversationPromise,
        requestVersion,
        messageId: assistantMessageId,
        updateMessages: setMessages,
      });
      setIsLoading(false);
      return;
    }

    // Online path
    try {
      const headers = await authHeaders();
      const ctrl = new AbortController();
      const tid  = setTimeout(() => ctrl.abort(), FETCH_TIMEOUT_MS);
      let res;
      try {
        res = await fetch(`${BACKEND_URL}/api/chat`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', ...headers },
          body: JSON.stringify({ message: trimmed, conversation }),
          signal: ctrl.signal,
        });
      } finally {
        clearTimeout(tid);
      }
      if (!res.ok) {
        const error = new Error(`HTTP ${res.status}`);
        error.status = res.status;
        throw error;
      }
      const data = await res.json();
      if (requestVersion !== chatRequestVersion.current) return;
      isOffline.current = false;
      const assistantMessageId = Date.now() + 1;
      setMessages(prev => [...prev, {
        id: assistantMessageId, sender: 'assistant',
        text: data.reply || 'The system responded but returned no guidance.',
        feedback: null, source: data.source || 'rag',
        feedbackToken: data.feedback_token || null,
        latency_ms: data.latency_ms, userText: trimmed,
      }]);
      persistPromptHistoryInBackground({
        prompt: trimmed,
        response: data.reply || 'The system responded but returned no guidance.',
        source: data.source || 'rag',
        latencyMs: data.latency_ms,
        feedbackToken: data.feedback_token || null,
        conversationPromise,
        requestVersion,
        messageId: assistantMessageId,
        updateMessages: setMessages,
      });
      setStatus(data.source === 'rag' || data.source === 'scope' || data.source === 'general' || data.source === 'help'
        ? 'Online'
        : 'Offline');
    } catch (error) {
      if (requestVersion !== chatRequestVersion.current) return;
      if (isAuthenticationFailure(error)) {
        setMessages(prev => [...prev, {
          id: Date.now() + 1,
          sender: 'assistant',
          text: AUTH_FAILURE_REPLY,
          feedback: null,
          source: null,
          userText: trimmed,
        }]);
        return;
      }

      isOffline.current = true;
      setStatus('Offline');
      const { answer, matched } = searchFaq(trimmed);
      const assistantMessageId = Date.now() + 1;
      setMessages(prev => [...prev, {
        id: assistantMessageId, sender: 'assistant',
        text: matched ? answer : '', feedback: null,
        source: matched ? 'offline-cache' : 'offline-topics',
        userText: trimmed,
      }]);
      persistPromptHistoryInBackground({
        prompt: trimmed,
        response: matched ? answer : '',
        source: matched ? 'offline-cache' : 'offline-topics',
        conversationPromise,
        requestVersion,
        messageId: assistantMessageId,
        updateMessages: setMessages,
      });
    } finally {
      setIsLoading(false);
    }
  }, [authHeaders, chatMode, ensureConversation, isLoading, messages, persistPromptHistoryInBackground]);

  const handleSubmit      = e => { e.preventDefault(); sendMessage(input); };
  const handleRetry       = useCallback(t => { if (t) sendMessage(t); }, [sendMessage]);
  const handleTopicSelect = useCallback(l => sendMessage(l), [sendMessage]);

  // ── Sidebar send ──
  const sendSideMessage = useCallback(async (text) => {
    const trimmed = (text || '').trim();
    if (!trimmed || sideLoading) return;

    const conversation = getConversationTurns(sideMessages);
    const userMsg = { id: Date.now(), sender: 'user', text: trimmed, source: null };
    setSideMessages(prev => [...prev, userMsg]);
    setSideInput('');
    setSideLoading(true);

    if (isOffline.current) {
      const { answer, matched } = searchFaq(trimmed);
      const assistantMessageId = Date.now() + 1;
      setSideMessages(prev => [...prev, {
        id: assistantMessageId, sender: 'assistant',
        text: matched ? answer : '', source: matched ? 'offline-cache' : 'offline-topics',
        userText: trimmed,
      }]);
      persistPromptHistoryInBackground({
        prompt: trimmed,
        response: matched ? answer : '',
        source: matched ? 'offline-cache' : 'offline-topics',
        channel: 'sidebar',
        messageId: assistantMessageId,
        updateMessages: setSideMessages,
      });
      setSideLoading(false);
      return;
    }

    try {
      const headers = await authHeaders();
      const ctrl = new AbortController();
      const tid  = setTimeout(() => ctrl.abort(), FETCH_TIMEOUT_MS);
      let res;
      try {
        res = await fetch(`${BACKEND_URL}/api/chat`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', ...headers },
          body: JSON.stringify({ message: trimmed, conversation }),
          signal: ctrl.signal,
        });
      } finally {
        clearTimeout(tid);
      }
      if (!res.ok) {
        const error = new Error(`HTTP ${res.status}`);
        error.status = res.status;
        throw error;
      }
      const data = await res.json();
      const assistantMessageId = Date.now() + 1;
      setSideMessages(prev => [...prev, {
        id: assistantMessageId, sender: 'assistant',
        text: data.reply || 'No guidance returned.',
        source: data.source || 'rag', userText: trimmed,
      }]);
      persistPromptHistoryInBackground({
        prompt: trimmed,
        response: data.reply || 'No guidance returned.',
        source: data.source || 'rag',
        latencyMs: data.latency_ms,
        channel: 'sidebar',
        messageId: assistantMessageId,
        updateMessages: setSideMessages,
      });
    } catch (error) {
      if (isAuthenticationFailure(error)) {
        setSideMessages(prev => [...prev, {
          id: Date.now() + 1,
          sender: 'assistant',
          text: AUTH_FAILURE_REPLY,
          source: null,
          userText: trimmed,
        }]);
        return;
      }

      const { answer, matched } = searchFaq(trimmed);
      const assistantMessageId = Date.now() + 1;
      setSideMessages(prev => [...prev, {
        id: assistantMessageId, sender: 'assistant',
        text: matched ? answer : '', source: matched ? 'offline-cache' : 'offline-topics',
        userText: trimmed,
      }]);
      persistPromptHistoryInBackground({
        prompt: trimmed,
        response: matched ? answer : '',
        source: matched ? 'offline-cache' : 'offline-topics',
        channel: 'sidebar',
        messageId: assistantMessageId,
        updateMessages: setSideMessages,
      });
    } finally {
      setSideLoading(false);
    }
  }, [authHeaders, persistPromptHistoryInBackground, sideLoading, sideMessages]);

  const handleFeedback = useCallback(async (messageId, rating) => {
    const msg  = messages.find(m => m.id === messageId);
    if (!msg?.feedbackToken) return;
    try {
      const response = await fetch(`${BACKEND_URL}/api/feedback`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...await authHeaders() },
        body: JSON.stringify({ feedback_token: msg.feedbackToken, rating: rating === 'up' ? 1 : 2 }),
      });
      if (!response.ok) throw new Error(`Feedback request failed (${response.status})`);
      const result = await response.json();
      const recordedRating = result.rating === 'thumbs_up' ? 'up' : 'down';
      setMessages(prev => prev.map(m => m.id === messageId ? { ...m, feedback: recordedRating } : m));
      setFeedbackError('');
      if (db && msg.historyId && session?.uid) {
        await updateDoc(doc(db, 'users', session.uid, 'history', msg.historyId), {
          rating: recordedRating === 'up' ? 1 : 2,
        }).catch(error => console.error('Unable to update local feedback history:', error));
      }
    } catch { setFeedbackError('Unable to save feedback. Please try again.'); }
  }, [authHeaders, messages, session]);

  // ── New chat ──
  const newChat = () => {
    chatRequestVersion.current += 1;
    pendingConversationRef.current = null;
    setMessages([]);
    setChatMode(false);
    setActiveConversationId(null);
    setSelectedHistoryId(null);
    setIsLoading(false);
    setInput('');
    setTimeout(() => inputRef.current?.focus(), 50);
  };

  const selectHistory = useCallback((conversationId) => {
    if (!conversations.some(conversation => conversation.id === conversationId)) return;
    loadConversation(conversationId, true);
  }, [conversations, loadConversation]);

  if (authLoading) {
    return <main className="login-page"><p className="login-loading">Loading…</p></main>;
  }

  if (passwordResetMode) {
    return (
      <PasswordResetScreen
        onComplete={() => {
          setPasswordResetMode(false);
          setSession(null);
        }}
      />
    );
  }

  if (!session) return <LoginScreen authNotice={authNotice} />;

  if ((accountRole === 'admin' || accountRole === 'superadmin') && window.location.pathname !== '/chat') {
    const isSuperAdmin = accountRole === 'superadmin';
    if (window.location.pathname !== (isSuperAdmin ? '/superadmin' : '/admin')) {
      window.history.replaceState({}, '', isSuperAdmin ? '/superadmin' : '/admin');
    }
    return <AdminDashboard superAdmin={isSuperAdmin} session={session} onLogout={handleLogout} />;
  }

  if (window.location.pathname === '/admin' || window.location.pathname === '/superadmin') {
    window.history.replaceState({}, '', '/chat');
  }

  return (
    <div className="app-shell">

      {/* ── Floating bubble button ── */}
      <button
        className={`floating-bubble ${sidebarOpen ? 'bubble-hidden' : ''}`}
        onClick={() => setSidebarOpen(true)}
        aria-label="Open assistant"
        title="Open SmartOpsSupportHub assistant"
      >
        <img src="/bubble-logo.png" alt="" className="bubble-img" />
      </button>

      {/* ── Sidebar backdrop ── */}
      {sidebarOpen && (
        <div className="sidebar-backdrop" onClick={() => setSidebarOpen(false)} aria-hidden="true" />
      )}

      {/* ── Sidebar panel ── */}
      <aside className={`sidebar-panel ${sidebarOpen ? 'sidebar-open' : 'sidebar-closed'}`}>
        <div className="sidebar-header">
          <div className="sidebar-header-left">
            <img src="/bubble-logo.png" alt="SmartOpsSupportHub" className="sidebar-avatar" />
            <div>
              <p className="sidebar-title">SmartOpsSupportHub</p>
              <span className={`status-pill ${status === 'Offline' ? 'offline' : 'online'}`}>{status}</span>
            </div>
          </div>
          <button className="sidebar-close-btn" onClick={() => setSidebarOpen(false)} aria-label="Close"><Icon name="close" /></button>
        </div>

        <div className="sidebar-messages">
          {sideMessages.length === 0 && (
            <div className="sidebar-empty">
              <p>Hi! Ask me anything about workplace procedures.</p>
            </div>
          )}
          {sideMessages.map(msg => (
            <SideMessage key={msg.id} message={msg}
              onTopicSelect={t => sendSideMessage(t)} />
          ))}
          {sideLoading && (
            <div className="side-msg-row side-msg-assistant">
              <div className="side-bubble-assistant loading-bubble">
                <span className="dot" /><span className="dot" /><span className="dot" />
              </div>
            </div>
          )}
          <div ref={sideEndRef} />
        </div>

        <form className="sidebar-composer"
          onSubmit={e => { e.preventDefault(); sendSideMessage(sideInput); }}>
          <input
            ref={sideInputRef}
            type="text"
            value={sideInput}
            onChange={e => setSideInput(e.target.value)}
            placeholder="Ask a question…"
            disabled={sideLoading}
            aria-label="Sidebar message"
          />
          <button type="submit" disabled={sideLoading || !sideInput.trim()} aria-label="Send">
            <Icon name={sideLoading ? 'more' : 'send'} />
          </button>
        </form>
      </aside>

      {/* ── Topbar ── */}
      <header className="topbar">
        <div className="topbar-left">
          <img src="/bubble-logo.png" alt="SmartOpsSupportHub" className="topbar-logo-img" />
          <span className="topbar-name">SmartOpsSupportHub</span>
        </div>
        <div className="topbar-right">
          <button
            className="topbar-btn history-toggle-btn"
            onClick={() => setHistoryOpen(open => !open)}
            title={historyOpen ? 'Hide prompt history' : 'Show prompt history'}
            aria-expanded={historyOpen}
          >
            <Icon name="history" /> History
          </button>
          {chatMode && (
            <button className="topbar-btn new-chat-btn" onClick={newChat} title="New chat">
              <Icon name="plus" /> New chat
            </button>
          )}
          <span className={`status-pill ${status === 'Offline' ? 'offline' : 'online'}`}>
            {status}
          </span>
          <span className="access-type-badge">
            Access Type: {profile?.role || profile?.access_type || 'User'}
          </span>
          <button className="topbar-icon-btn" onClick={() => setDarkMode(d => !d)} aria-label="Toggle dark mode">
            <Icon name={darkMode ? 'sun' : 'moon'} />
          </button>
          <AccountMenu
            profile={profile}
            email={session.email}
            onLogout={handleLogout}
            onPairExtension={createExtensionPairing}
            onResetPassword={() => {
              setPasswordResetMode(true);
            }}
          />
        </div>
      </header>

      {feedbackError && <div className="feedback-error" role="alert">{feedbackError}</div>}

      {announcements.length > 0 && <section className="announcement-banner" aria-label="Announcements">
        <strong>{announcements[0].title}</strong><span>{announcements[0].body}</span>
        {announcements.length > 1 && <details><summary>View all {announcements.length} announcements</summary>
          <ul>{announcements.map(item => <li key={item.id}><strong>{item.title}</strong><p>{item.body}</p></li>)}</ul>
        </details>}
      </section>}

      {/* ── Main ── */}
      <div className="workspace-shell">
        <HistoryPanel
          items={conversations.map(conversation => ({
            id: conversation.id,
            title: conversation.title,
            createdAt: conversation.updated_at,
          }))}
          isOpen={historyOpen}
          selectedId={selectedHistoryId}
          onSelect={selectHistory}
          onNewChat={newChat}
        />

        <main className="chat-main">

          {/* HOME SCREEN */}
          {!chatMode && (
            <div className="home-screen">
              <div className="home-greeting">
                <h1 className="greeting-title">How can I help you?</h1>
                <p className="greeting-sub">
                  Ask about SOPs, troubleshooting, or any workplace procedure.
                </p>
              </div>

              <form className="composer-wrap" onSubmit={handleSubmit}>
                <div className="composer-box">
                  <input
                    ref={inputRef}
                    type="text"
                    className="composer-input"
                    value={input}
                    onChange={e => setInput(e.target.value)}
                    placeholder="Ask me anything…"
                    aria-label="Question"
                    disabled={isLoading}
                    autoFocus
                  />
                  <button type="submit" className="composer-send"
                    disabled={isLoading || !input.trim()} aria-label="Send">
                    <Icon name="send" />
                  </button>
                </div>
                <p className="composer-hint">
                  39 offline protocols · Powered by Gemini 3.1 Flash Lite
                </p>
              </form>

              {/* Suggestion chips */}
              <div className="suggestions-grid">
                {SUGGESTIONS.map(s => (
                  <button key={s.query} className="suggestion-chip"
                    onClick={() => sendMessage(s.query)}>
                    <Icon name={s.icon} className="chip-icon" />
                    <span className="chip-label">{s.label}</span>
                  </button>
                ))}
              </div>
            </div>
          )}

          {/* CHAT SCREEN */}
          {chatMode && (
            <div className="messages-area">
              {messages.map(msg => (
                <MessageRow key={msg.id} message={msg}
                  selected={msg.historyId === selectedHistoryId}
                  onFeedback={handleFeedback}
                  onRetry={handleRetry}
                  onTopicSelect={handleTopicSelect}
                />
              ))}
              {isLoading && <TypingRow />}
              <div ref={chatEndRef} />
            </div>
          )}
        </main>
      </div>

      {/* ── Pinned composer (chat mode only) ── */}
      {chatMode && (
        <div className="composer-footer">
          <form className="composer-wrap" onSubmit={handleSubmit}>
            <div className="composer-box">
              <input
                ref={inputRef}
                type="text"
                className="composer-input"
                value={input}
                onChange={e => setInput(e.target.value)}
                placeholder="Ask a follow-up…"
                aria-label="Message"
                disabled={isLoading}
              />
              <button type="submit" className="composer-send"
                disabled={isLoading || !input.trim()} aria-label="Send">
                <Icon name={isLoading ? 'more' : 'send'} />
              </button>
            </div>
            <p className="composer-hint">
              SmartOpsSupportHub can make mistakes. Verify critical procedures.
            </p>
          </form>
        </div>
      )}

    </div>
  );
}
