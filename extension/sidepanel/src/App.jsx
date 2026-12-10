/**
 * App.jsx — AssistFlow Side Panel
 *
 * Offline detection:
 *  - Tracks connectivity in an isOffline ref so consecutive offline queries
 *    skip the backend fetch entirely and answer from the local FAQ instantly.
 *  - Uses a 5s fetch timeout (down from 30s) so the first offline failure
 *    is detected quickly rather than hanging.
 *  - Polls GET /api/health every 30s while offline to auto-recover.
 *  - When back online, clears the offline flag and resumes normal flow.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { getIdToken, onAuthStateChanged, signInWithCustomToken, signOut } from 'firebase/auth';
import { searchFaq, getTopicList } from './offlineFaq.js';
import { auth, isConfigured } from './firebaseClient.js';

const BACKEND_URL      = import.meta.env.VITE_BACKEND_URL || 'http://127.0.0.1:8000';
const WEBAPP_URL       = import.meta.env.VITE_WEBAPP_URL || 'http://localhost:3000';
const FETCH_TIMEOUT_MS = 5000;   // max wait before treating backend as unreachable
const HEALTH_POLL_MS   = 30000;  // how often to re-probe when offline

const WELCOME_MESSAGE = {
  id: 'welcome',
  sender: 'assistant',
  text: "Hi, I'm AssistFlow. I can help with troubleshooting steps, SOP guidance, and downtime procedures. Ask me anything or highlight text on the page to send it as a query.",
  feedback: null,
  source: null,
};

function getConversationTurns(messages) {
  return messages
    .filter(message => (
      (message.sender === 'user' || message.sender === 'assistant') &&
      message.text?.trim() &&
      message.id !== 'welcome'
    ))
    .slice(-12)
    .map(message => ({
      role: message.sender,
      content: message.text.slice(0, 1200),
    }));
}

// ---------------------------------------------------------------------------
// Markdown-lite renderer
// ---------------------------------------------------------------------------

/**
 * Strips leading markdown bold markers from a line.
 * e.g. "**1. Do this**" → "1. Do this"
 */
function stripBold(text) {
  return text.replace(/\*\*(.*?)\*\*/g, '$1');
}

/**
 * Splits inline text into alternating plain/bold segments for rendering.
 * "Check **this** carefully" → [{bold:false,text:"Check "},{bold:true,text:"this"},{bold:false,text:" carefully"}]
 */
function parseInline(text) {
  const parts = [];
  const regex = /\*\*(.*?)\*\*/g;
  let last = 0;
  let match;
  while ((match = regex.exec(text)) !== null) {
    if (match.index > last) parts.push({ bold: false, text: text.slice(last, match.index) });
    parts.push({ bold: true, text: match[1] });
    last = match.index + match[0].length;
  }
  if (last < text.length) parts.push({ bold: false, text: text.slice(last) });
  return parts.length ? parts : [{ bold: false, text }];
}

function InlineText({ text }) {
  const parts = parseInline(text);
  return (
    <>
      {parts.map((p, i) =>
        p.bold ? <strong key={i}>{p.text}</strong> : <span key={i}>{p.text}</span>
      )}
    </>
  );
}

/**
 * Detects whether a reply is a numbered list and returns the steps.
 * Handles Gemini output formats:
 *   "1. Step"  "1) Step"  "**1. Step**"  "Step 1: ..."
 */
function parseSteps(text) {
  const lines = text.split('\n').map(l => stripBold(l.trim())).filter(Boolean);
  const stepPattern = /^(\d+[.):]\s+|step\s+\d+[.:]\s*)/i;
  const steps = lines.filter(l => stepPattern.test(l));
  if (steps.length >= 2) {
    return steps.map(l => l.replace(stepPattern, '').trim());
  }
  return null;
}

// ---------------------------------------------------------------------------
// Offline topic list — shown when no FAQ entry matches
// ---------------------------------------------------------------------------

function TopicList({ onSelect }) {
  const topics = getTopicList();
  return (
    <div className="topic-list">
      <p className="topic-list-heading">I can help with these topics while offline:</p>
      <ul>
        {topics.map((label, i) => (
          <li key={i}>
            <button className="topic-btn" onClick={() => onSelect(label)}>
              {label}
            </button>
          </li>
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
  'scope':         { label: 'Supported topics', cls: 'source-rag'   },
  'general':       { label: 'General guidance', cls: 'source-rag'   },
};

function SourceBadge({ source }) {
  if (!source || source === null) return null;
  const { label, cls } = SOURCE_LABELS[source] || { label: source, cls: 'source-rag' };
  return <span className={`source-badge ${cls}`}>{label}</span>;
}

// ---------------------------------------------------------------------------
// Sub-components
// ---------------------------------------------------------------------------

function StepList({ steps }) {
  return (
    <ol className="steps-list" aria-label="Step-by-step instructions">
      {steps.map((step, i) => (
        <li key={i}><InlineText text={step} /></li>
      ))}
    </ol>
  );
}

function MessageBubble({ message, onFeedback, onRetry, onTopicSelect }) {
  const isAssistant = message.sender === 'assistant';
  const isError     = message.source === 'fallback';
  const isTopics    = message.source === 'offline-topics';
  const steps       = isAssistant && !isTopics ? parseSteps(message.text) : null;

  return (
    <div
      className={`message-row ${isAssistant ? 'assistant' : 'user'}`}
      role="listitem"
    >
      <div className={`message-bubble ${isError ? 'bubble-error' : ''}`}>

        {/* Topic list for no-match offline responses */}
        {isTopics
          ? <TopicList onSelect={onTopicSelect} />
          : steps
            ? <StepList steps={steps} />
            : <p className="bubble-text"><InlineText text={message.text} /></p>
        }

        {/* Source badge + feedback row — only on assistant messages */}
        {isAssistant && message.id !== 'welcome' && !isTopics && (
          <div className="bubble-footer">
            <SourceBadge source={message.source} />

            {/* Retry button on error/fallback */}
            {isError && onRetry && (
              <button className="retry-btn" onClick={() => onRetry(message.userText)}>
                ↺ Retry
              </button>
            )}

            {/* Thumbs up/down — not shown on error messages */}
            {!isError && message.feedbackToken && (
              <div className="feedback-row" aria-label="Rate this response">
                <button
                  className={`feedback-btn ${message.feedback === 'up' ? 'active-up' : ''}`}
                  onClick={() => onFeedback(message.id, 'up')}
                  aria-label="Helpful"
                  title="Helpful"
                  disabled={message.feedback !== null}
                >👍</button>
                <button
                  className={`feedback-btn ${message.feedback === 'down' ? 'active-down' : ''}`}
                  onClick={() => onFeedback(message.id, 'down')}
                  aria-label="Not helpful"
                  title="Not helpful"
                  disabled={message.feedback !== null}
                >👎</button>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

function SelectedTextBanner({ text, onUse, onDismiss }) {
  if (!text) return null;
  return (
    <div className="selected-banner" role="status" aria-live="polite">
      <span className="selected-preview">
        "{text.slice(0, 80)}{text.length > 80 ? '…' : ''}"
      </span>
      <div className="selected-actions">
        <button className="banner-btn use" onClick={onUse}>Use as query</button>
        <button className="banner-btn dismiss" onClick={onDismiss} aria-label="Dismiss">✕</button>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Main App
// ---------------------------------------------------------------------------

export default function App() {
  const [authUser, setAuthUser] = useState(null);
  const [authLoading, setAuthLoading] = useState(true);
  const [pairCode, setPairCode] = useState('');
  const [pairError, setPairError] = useState('');
  const [feedbackError, setFeedbackError] = useState('');
  const [pairBusy, setPairBusy] = useState(false);
  const [messages,     setMessages]     = useState([WELCOME_MESSAGE]);
  const [input,        setInput]        = useState('');
  const [status,       setStatus]       = useState('Online');
  const [isLoading,    setIsLoading]    = useState(false);
  const [platform,     setPlatform]     = useState('');
  const [selectedText, setSelectedText] = useState('');
  const [pageContext,  setPageContext]   = useState(null);
  const [darkMode,     setDarkMode]     = useState(() => {
    try {
      const stored = localStorage.getItem('assistflow-dark');
      if (stored !== null) return stored === 'true';
    } catch { /* storage may be unavailable */ }
    return window.matchMedia('(prefers-color-scheme: dark)').matches;
  });

  const chatEndRef = useRef(null);
  const inputRef   = useRef(null);
  const activeUidRef = useRef(null);
  const sessionVersionRef = useRef(0);

  // Connectivity ref — does NOT cause re-renders, used only in sendMessage logic.
  // true  = backend known unreachable, serve FAQ instantly
  // false = backend presumed reachable, attempt fetch
  const isOffline = useRef(false);

  useEffect(() => {
    if (!auth) { setAuthLoading(false); return undefined; }
    let active = true;
    const unsubscribe = onAuthStateChanged(auth, async user => {
      if (!user) {
        if (active) {
          sessionVersionRef.current += 1;
          activeUidRef.current = null;
          setAuthUser(null); setAuthLoading(false);
          setMessages([WELCOME_MESSAGE]); setInput(''); setSelectedText(''); setPageContext(null); setFeedbackError(''); setIsLoading(false);
          isOffline.current = false; setStatus('Online');
        }
        return;
      }
      if (active && activeUidRef.current && activeUidRef.current !== user.uid) {
        sessionVersionRef.current += 1;
        setMessages([WELCOME_MESSAGE]); setInput(''); setSelectedText(''); setPageContext(null); setFeedbackError(''); setIsLoading(false);
        setAuthUser(null); isOffline.current = false; setStatus('Online');
      }
      activeUidRef.current = user.uid;
      try {
        const token = await getIdToken(user, true);
        let response;
        try {
          response = await fetch(`${BACKEND_URL}/api/me`, { headers: { Authorization: `Bearer ${token}` } });
        } catch {
          if (active && auth.currentUser?.uid === user.uid) setAuthUser(user);
          return;
        }
        if (!response.ok) throw new Error('Account authorization failed');
        if (active && auth.currentUser?.uid === user.uid) setAuthUser(user);
      } catch {
        if (active && auth.currentUser?.uid === user.uid) await signOut(auth);
      } finally { if (active) setAuthLoading(false); }
    });
    return () => { active = false; unsubscribe(); };
  }, []);

  const connectAccount = async event => {
    event.preventDefault();
    setPairBusy(true); setPairError('');
    try {
      const response = await fetch(`${BACKEND_URL}/api/extension/redeem`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ code: pairCode.trim().toUpperCase() }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || 'Pairing failed.');
      await signInWithCustomToken(auth, data.custom_token);
      setPairCode('');
    } catch (error) { setPairError(error.message); }
    finally { setPairBusy(false); }
  };

  // Apply / remove dark class on <html>
  useEffect(() => {
    document.documentElement.classList.toggle('dark', darkMode);
    try { localStorage.setItem('assistflow-dark', String(darkMode)); } catch { /* ignore */ }
  }, [darkMode]);

  // Health poll — while offline, probe /api/health every 30s.
  // When the backend responds, clear the offline flag and restore the status pill.
  useEffect(() => {
    let timer = null;

    const probe = async () => {
      if (!isOffline.current) return;
      try {
        const res = await fetch(`${BACKEND_URL}/api/health`, { signal: AbortSignal.timeout(3000) });
        if (res.ok) {
          isOffline.current = false;
          setStatus('Online');
        }
      } catch {
        // Still offline — try again on next tick
      } finally {
        if (isOffline.current) {
          timer = setTimeout(probe, HEALTH_POLL_MS);
        }
      }
    };

    if (status === 'Offline') {
      timer = setTimeout(probe, HEALTH_POLL_MS);
    }

    return () => clearTimeout(timer);
  }, [status]);

  // Auto-scroll to bottom on new messages
  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, isLoading]);

  // ---------------------------------------------------------------------------
  // Chrome runtime — PANEL_READY + message listeners
  // ---------------------------------------------------------------------------
  useEffect(() => {
    if (!chrome?.runtime) return;

    // Ask background for last known tab context
    chrome.runtime.sendMessage({ type: 'PANEL_READY' }, (response) => {
      if (response?.context) applyTabContext(response.context);
    });

    const handler = (message) => {
      if (message.type === 'TAB_CONTEXT' || message.type === 'PAGE_CONTEXT') {
        applyTabContext(message);
      }
      if (message.type === 'PAGE_DATA' && message.data) {
        setPageContext(message.data);
      }
      if (message.type === 'TEXT_SELECTED' && message.selectedText) {
        setSelectedText(message.selectedText);
      }
      if (message.type === 'CONTEXT_MENU_QUERY' && message.selectedText) {
        setInput(message.selectedText);
        inputRef.current?.focus();
      }
    };

    chrome.runtime.onMessage.addListener(handler);
    return () => chrome.runtime.onMessage.removeListener(handler);
  }, []);

  function applyTabContext(ctx) {
    if (ctx?.platform) setPlatform(ctx.platform);
    else if (ctx?.hostname) setPlatform(ctx.hostname);
  }

  // ---------------------------------------------------------------------------
  // Send a message — offline-aware
  //
  // If isOffline.current is true (backend known unreachable), skip the fetch
  // entirely and answer from the local FAQ immediately.
  // On first failure, mark offline, reduce timeout to FETCH_TIMEOUT_MS so
  // subsequent first-attempt failures are fast, and start the health poll.
  // ---------------------------------------------------------------------------
  const sendMessage = useCallback(async (text) => {
    const trimmed = (text || '').trim();
    if (!trimmed || isLoading || !authUser) return;
    const sessionVersion = sessionVersionRef.current;

    const userMsg = { id: Date.now(), sender: 'user', text: trimmed, feedback: null, source: null };
    setMessages((prev) => [...prev, userMsg]);
    setInput('');
    setSelectedText('');
    setIsLoading(true);

    // ── Fast path: already know we're offline ────────────────────────────
    if (isOffline.current) {
      const { answer, matched } = searchFaq(trimmed);
      setMessages((prev) => [...prev, {
        id:       Date.now() + 1,
        sender:   'assistant',
        text:     matched ? answer : '',
        feedback: null,
        source:   matched ? 'offline-cache' : 'offline-topics',
        userText: trimmed,
      }]);
      setIsLoading(false);
      return;
    }

    // ── Normal path: try the backend ─────────────────────────────────────
    const body = {
      message: trimmed,
      conversation: getConversationTurns(messages),
    };
    if (pageContext && Object.keys(pageContext).length > 0) {
      body.page_context = pageContext;
    }

    try {
      const controller = new AbortController();
      const timeoutId  = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);

      const res = await fetch(`${BACKEND_URL}/api/chat`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${await getIdToken(authUser)}` },
        body: JSON.stringify(body),
        signal: controller.signal,
      }).finally(() => clearTimeout(timeoutId));

      if (!res.ok) {
        const error = new Error(`HTTP ${res.status}`);
        error.status = res.status;
        throw error;
      }
      const data = await res.json();
      if (sessionVersion !== sessionVersionRef.current) return;

      // Successful response — ensure offline flag is clear
      isOffline.current = false;
      setMessages((prev) => [...prev, {
        id:         Date.now() + 1,
        sender:     'assistant',
        text:       data.reply || 'The system responded but returned no guidance.',
        feedback:   null,
        feedbackToken: data.feedback_token || null,
        source:     data.source || 'rag',
        latency_ms: data.latency_ms,
        userText:   trimmed,
      }]);
      setStatus(data.source === 'rag' || data.source === 'scope' || data.source === 'general'
        ? 'Online'
        : 'Offline');
    } catch (error) {
      if (sessionVersion !== sessionVersionRef.current) return;
      if (error.status === 401 || error.status === 403) {
        setMessages((prev) => [...prev, {
          id: Date.now() + 1, sender: 'assistant',
          text: 'Online support requires account authentication in the extension. Use the AssistFlow web app for online support.',
          feedback: null, source: 'fallback', userText: trimmed,
        }]);
        return;
      }
      // ── Fetch failed — mark offline, serve FAQ instantly ───────────────
      isOffline.current = true;
      setStatus('Offline');

      const { answer, matched } = searchFaq(trimmed);
      setMessages((prev) => [...prev, {
        id:       Date.now() + 1,
        sender:   'assistant',
        text:     matched ? answer : '',
        feedback: null,
        source:   matched ? 'offline-cache' : 'offline-topics',
        userText: trimmed,
      }]);
    } finally {
      if (sessionVersion === sessionVersionRef.current) setIsLoading(false);
    }
  }, [authUser, isLoading, messages, pageContext]);

  const handleSubmit = (e) => {
    e.preventDefault();
    sendMessage(input);
  };

  // Retry — re-sends the original user query that produced an error message
  const handleRetry = useCallback((originalText) => {
    if (originalText) sendMessage(originalText);
  }, [sendMessage]);

  // Topic select — agent taps a topic from the offline list
  const handleTopicSelect = useCallback((label) => {
    sendMessage(label);
  }, [sendMessage]);

  // ---------------------------------------------------------------------------
  // Feedback
  // ---------------------------------------------------------------------------
  const handleFeedback = useCallback(async (messageId, rating) => {
    const msg      = messages.find((m) => m.id === messageId);
    if (!msg?.feedbackToken) return;
    const sessionVersion = sessionVersionRef.current;

    try {
      const response = await fetch(`${BACKEND_URL}/api/feedback`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${await getIdToken(authUser)}` },
        body: JSON.stringify({ feedback_token: msg.feedbackToken, rating: rating === 'up' ? 1 : 2 }),
      });
      if (!response.ok) throw new Error(`Feedback request failed (${response.status})`);
      const result = await response.json();
      if (sessionVersion !== sessionVersionRef.current) return;
      setMessages(prev => prev.map(message => message.id === messageId
        ? { ...message, feedback: result.rating === 'thumbs_up' ? 'up' : 'down' } : message));
      setFeedbackError('');
    } catch { if (sessionVersion === sessionVersionRef.current) setFeedbackError('Unable to save feedback. Please try again.'); }
  }, [authUser, messages]);

  // ---------------------------------------------------------------------------
  // Render
  // ---------------------------------------------------------------------------
  if (authLoading) return <main className="extension-pairing" role="status">Checking AssistFlow account…</main>;
  if (!authUser) return <main className="extension-pairing">
    <h1>Connect AssistFlow</h1>
    <p>Sign in to the web app, open the account menu, and choose “Connect Chrome extension.”</p>
    <a href={WEBAPP_URL} target="_blank" rel="noreferrer">Open AssistFlow web app</a>
    {!isConfigured ? <p role="alert">Firebase is not configured for this extension build.</p> :
      <form onSubmit={connectAccount}>
        <label htmlFor="pair-code">Pairing code</label>
        <input id="pair-code" value={pairCode} onChange={event => setPairCode(event.target.value.toUpperCase())}
          maxLength={16} autoComplete="off" required pattern="[A-Z2-7]{16}" />
        <button type="submit" disabled={pairBusy}>{pairBusy ? 'Connecting…' : 'Connect account'}</button>
      </form>}
    {pairError && <p role="alert">{pairError}</p>}
  </main>;
  return (
    <div className="app-shell">
      <header className="topbar" role="banner">
        <div className="topbar-left">
          <p className="eyebrow">
            {platform ? `Active on ${platform}` : 'Workspace Support'}
          </p>
          <h1>AssistFlow</h1>
          {pageContext?.subject && (
            <p className="context-label" title={pageContext.subject}>
              📋 {pageContext.ticketId ? `#${pageContext.ticketId} · ` : ''}{pageContext.subject.slice(0, 40)}{pageContext.subject.length > 40 ? '…' : ''}
            </p>
          )}
        </div>
        <div className="topbar-right">
          <button className="dark-toggle" onClick={() => signOut(auth)} aria-label="Disconnect AssistFlow account" title="Disconnect account">Sign out</button>
          <button
            className="dark-toggle"
            onClick={() => setDarkMode(d => !d)}
            aria-label={darkMode ? 'Switch to light mode' : 'Switch to dark mode'}
            title={darkMode ? 'Light mode' : 'Dark mode'}
          >
            {darkMode ? '☀️' : '🌙'}
          </button>
          <span className={`status-pill ${status === 'Offline' ? 'offline' : 'online'}`}>
            {status}
          </span>
        </div>
      </header>

      {feedbackError && <p role="alert">{feedbackError}</p>}

      <SelectedTextBanner
        text={selectedText}
        onUse={() => sendMessage(selectedText)}
        onDismiss={() => setSelectedText('')}
      />

      <main className="chat-panel" role="list" aria-label="Conversation">
        {messages.map((msg) => (
          <MessageBubble
            key={msg.id}
            message={msg}
            onFeedback={handleFeedback}
            onRetry={handleRetry}
            onTopicSelect={handleTopicSelect}
          />
        ))}

        {isLoading && (
          <div className="message-row assistant" role="status" aria-live="polite">
            <div className="message-bubble loading-bubble">
              <span className="dot" /><span className="dot" /><span className="dot" />
            </div>
          </div>
        )}

        <div ref={chatEndRef} />
      </main>

      <form className="composer" onSubmit={handleSubmit} role="form" aria-label="Send a message">
        <input
          ref={inputRef}
          type="text"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Describe the issue or ask for a procedure…"
          aria-label="Issue description or question"
          disabled={isLoading}
        />
        <button type="submit" disabled={isLoading || !input.trim()} aria-label="Send">
          {isLoading ? '…' : '↑'}
        </button>
      </form>
    </div>
  );
}
