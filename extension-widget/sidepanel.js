// SmartOpsSupportHub side panel and embedded widget logic

const BACKEND_URL = 'https://assistflow-backend-ctbq.onrender.com';
const FETCH_TIMEOUT_MS = 15000;
const MAX_RENDERED_MESSAGES = 80;

const chatContainer = document.getElementById('chatContainer');
const faqList = document.getElementById('faqList');
const messageForm = document.getElementById('messageForm');
const messageInput = document.getElementById('messageInput');
const sendButton = document.getElementById('sendButton');
const statusBadge = document.getElementById('statusBadge');
const newChatButton = document.getElementById('newChatButton');
const themeButton = document.getElementById('themeButton');
const pairingPanel = document.getElementById('pairingPanel');
const appShell = document.getElementById('appShell');
const pairingForm = document.getElementById('pairingForm');
const pairingCode = document.getElementById('pairingCode');
const pairingButton = document.getElementById('pairingButton');
const pairingError = document.getElementById('pairingError');
const signOutButton = document.getElementById('signOutButton');

let isProcessing = false;
let isOffline = false;
let healthProbeTimer = null;
let firebaseSession = null;

function showConnected(connected) {
  pairingPanel.hidden = connected;
  appShell.hidden = !connected;
  if (connected) messageInput.focus();
  else pairingCode.focus();
}

async function clearAccount() {
  firebaseSession = null;
  await chrome.storage.local.remove('assistflowFirebaseSession');
  showConnected(false);
}

async function getFirebaseIdToken() {
  if (!firebaseSession) {
    const error = new Error('Connect your AssistFlow account first.');
    error.status = 401;
    throw error;
  }
  if (Date.now() + 60000 < firebaseSession.expiresAt) return firebaseSession.idToken;
  const response = await fetch(`https://securetoken.googleapis.com/v1/token?key=${encodeURIComponent(firebaseSession.apiKey)}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({ grant_type: 'refresh_token', refresh_token: firebaseSession.refreshToken }),
  });
  if (!response.ok) {
    const invalid = response.status === 400 || response.status === 401;
    if (invalid) await clearAccount();
    const error = new Error(invalid ? 'Firebase session expired. Pair again.' : 'Firebase refresh is temporarily unavailable.');
    error.status = invalid ? 401 : 503;
    throw error;
  }
  const data = await response.json();
  firebaseSession = {
    ...firebaseSession,
    idToken: data.id_token,
    refreshToken: data.refresh_token,
    expiresAt: Date.now() + Number(data.expires_in) * 1000,
  };
  await chrome.storage.local.set({ assistflowFirebaseSession: firebaseSession });
  return firebaseSession.idToken;
}

async function restoreAccount() {
  const stored = await chrome.storage.local.get('assistflowFirebaseSession');
  firebaseSession = stored.assistflowFirebaseSession || null;
  if (!firebaseSession) { showConnected(false); return; }
  try {
    const token = await getFirebaseIdToken();
    const response = await fetch(`${BACKEND_URL}/api/me`, { headers: { Authorization: `Bearer ${token}` } });
    if (response.status === 401 || response.status === 403) { await clearAccount(); return; }
  } catch (error) {
    if (error.status === 401) return;
    // A saved account can still use the local FAQ when the backend is offline.
  }
  showConnected(true);
}

pairingForm.addEventListener('submit', async event => {
  event.preventDefault();
  pairingButton.disabled = true;
  pairingError.hidden = true;
  try {
    const response = await fetch(`${BACKEND_URL}/api/extension/redeem`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code: pairingCode.value.trim().toUpperCase(), client: 'widget' }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || 'Pairing code was rejected.');
    const signIn = await fetch(`https://identitytoolkit.googleapis.com/v1/accounts:signInWithCustomToken?key=${encodeURIComponent(data.firebase_api_key)}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token: data.custom_token, returnSecureToken: true }),
    });
    if (!signIn.ok) throw new Error('Firebase could not complete extension sign-in. Request a new pairing code.');
    const credentials = await signIn.json();
    const authorized = await fetch(`${BACKEND_URL}/api/me`, {
      headers: { Authorization: `Bearer ${credentials.idToken}` },
    });
    if (!authorized.ok) throw new Error('This account is not authorized for AssistFlow.');
    firebaseSession = { apiKey: data.firebase_api_key, idToken: credentials.idToken,
      refreshToken: credentials.refreshToken, expiresAt: Date.now() + Number(credentials.expiresIn) * 1000 };
    await chrome.storage.local.set({ assistflowFirebaseSession: firebaseSession });
    pairingCode.value = '';
    showConnected(true);
  } catch (error) {
    pairingError.textContent = error.message;
    pairingError.hidden = false;
  } finally { pairingButton.disabled = false; }
});

signOutButton.addEventListener('click', clearAccount);

function getStoredTheme() {
  try {
    return localStorage.getItem('smartops-dark') === 'true';
  } catch {
    return false;
  }
}

function setDarkMode(enabled) {
  document.documentElement.classList.toggle('dark', enabled);
  themeButton.textContent = enabled ? '☀' : '☾';
  try {
    localStorage.setItem('smartops-dark', String(enabled));
  } catch {
    // Theme preference is optional.
  }
}

function updateStatus(online) {
  statusBadge.textContent = online ? 'Online' : 'Offline';
  statusBadge.className = `status-pill ${online ? 'online' : 'offline'}`;
}

function scheduleHealthProbe() {
  clearTimeout(healthProbeTimer);
  healthProbeTimer = setTimeout(async () => {
    try {
      const controller = new AbortController();
      const timeoutId = setTimeout(() => controller.abort(), 3000);
      const response = await fetch(`${BACKEND_URL}/api/health`, {
        signal: controller.signal
      });
      clearTimeout(timeoutId);

      if (response.ok) {
        isOffline = false;
        updateStatus(true);
        return;
      }
    } catch {
      // Retry on the next scheduled probe.
    }
    scheduleHealthProbe();
  }, 30000);
}

function scrollToBottom() {
  requestAnimationFrame(() => {
    chatContainer.scrollTop = chatContainer.scrollHeight;
  });
}

function appendInlineText(parent, text) {
  const pattern = /\*\*(.*?)\*\*/g;
  let lastIndex = 0;
  let match;

  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIndex) {
      parent.appendChild(document.createTextNode(text.slice(lastIndex, match.index)));
    }

    const strong = document.createElement('strong');
    strong.textContent = match[1];
    parent.appendChild(strong);
    lastIndex = match.index + match[0].length;
  }

  if (lastIndex < text.length) {
    parent.appendChild(document.createTextNode(text.slice(lastIndex)));
  }
}

function appendAssistantContent(parent, content) {
  const lines = content.split('\n').map(line => line.trim()).filter(Boolean);
  const stepPattern = /^(\d+[.):]\s+|step\s+\d+[.:]\s*)/i;
  let stepList = null;

  for (const line of lines) {
    const stepMatch = line.match(stepPattern);

    if (stepMatch) {
      if (!stepList) {
        stepList = document.createElement('ol');
        stepList.className = 'steps-list';
        parent.appendChild(stepList);
      }

      const item = document.createElement('li');
      appendInlineText(item, line.replace(stepPattern, '').trim());
      stepList.appendChild(item);
      continue;
    }

    stepList = null;
    const paragraph = document.createElement('p');
    paragraph.className = 'assistant-paragraph';
    appendInlineText(paragraph, line);
    parent.appendChild(paragraph);
  }
}

function addMessage(type, content, source) {
  const row = document.createElement('div');
  row.className = `message-row ${type}`;

  if (type === 'assistant') {
    const avatar = document.createElement('img');
    avatar.className = 'message-avatar';
    avatar.src = 'icons/icon48.png';
    avatar.alt = '';
    row.appendChild(avatar);
  }

  const bubble = document.createElement('div');
  bubble.className = `message-bubble${type === 'system' ? ' system' : ''}`;
  if (type === 'assistant') {
    const contentElement = document.createElement('div');
    contentElement.className = 'assistant-content';
    appendAssistantContent(contentElement, content);
    bubble.appendChild(contentElement);
  } else {
    bubble.textContent = content;
  }

  if (source) {
    const badge = document.createElement('span');
    badge.className = 'source-badge';
    badge.textContent = getSourceLabel(source);
    bubble.appendChild(document.createTextNode(' '));
    bubble.appendChild(badge);
  }

  row.appendChild(bubble);
  chatContainer.appendChild(row);
  const messageRows = chatContainer.querySelectorAll('.message-row');
  if (messageRows.length > MAX_RENDERED_MESSAGES) {
    messageRows[0].remove();
  }
  scrollToBottom();
  return row;
}

function showTypingIndicator() {
  const row = document.createElement('div');
  row.className = 'message-row assistant';

  const avatar = document.createElement('img');
  avatar.className = 'message-avatar';
  avatar.src = 'icons/icon48.png';
  avatar.alt = '';
  row.appendChild(avatar);

  const indicator = document.createElement('div');
  indicator.className = 'typing-indicator';
  indicator.innerHTML = '<span></span><span></span><span></span>';
  row.appendChild(indicator);

  chatContainer.appendChild(row);
  scrollToBottom();
  return row;
}

function getSourceLabel(source) {
  const labels = {
    rag: 'AI · SOP',
    'offline-cache': 'Offline FAQ',
    fallback: 'No connection'
  };
  return labels[source] || source;
}

function renderFaqTopics() {
  faqList.replaceChildren();
  const fragment = document.createDocumentFragment();
  FAQ.forEach((entry) => {
    const button = document.createElement('button');
    button.className = 'faq-button';
    button.type = 'button';
    button.textContent = entry.label;
    button.addEventListener('click', () => sendMessage(entry.query));
    fragment.appendChild(button);
  });
  faqList.appendChild(fragment);
}

function resetChat() {
  clearTimeout(healthProbeTimer);
  isOffline = false;
  chatContainer.querySelectorAll('.message-row').forEach((row) => row.remove());
  renderFaqTopics();
  updateStatus(true);
  messageInput.value = '';
  messageInput.focus();
}

async function getAssistantResponse(message) {
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);

  try {
    const response = await fetch(`${BACKEND_URL}/api/chat`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${await getFirebaseIdToken()}` },
      body: JSON.stringify({ message }),
      signal: controller.signal
    });

    if (!response.ok) {
      const error = new Error(`HTTP ${response.status}`);
      error.status = response.status;
      throw error;
    }
    return await response.json();
  } finally {
    clearTimeout(timeoutId);
  }
}

async function sendMessage(message) {
  const trimmed = message.trim();
  if (!trimmed || isProcessing) return;

  isProcessing = true;
  messageInput.disabled = true;
  sendButton.disabled = true;
  messageInput.value = '';

  addMessage('user', trimmed);
  const typing = showTypingIndicator();

  try {
    if (isOffline) throw new Error('offline');

    const data = await getAssistantResponse(trimmed);
    typing.remove();

    const answer = data.reply || data.response || 'The system returned no guidance.';
    const source = data.source || 'rag';
    addMessage('assistant', answer, source);
    updateStatus(true);
  } catch (error) {
    typing.remove();
    if (error.status === 401 || error.status === 403) {
      addMessage('system', 'Online support requires account authentication in the extension. Use the AssistFlow web app for online support.');
      return;
    }
    const { answer, matched } = searchFaq(trimmed);

    isOffline = true;
    updateStatus(false);
    scheduleHealthProbe();

    if (matched) {
      addMessage('assistant', answer, 'offline-cache');
    } else if (error.name === 'AbortError') {
      addMessage('system', 'Request timed out. Try again or choose a topic from the FAQ.');
    } else {
      addMessage('system', 'The assistant is offline. Choose a matching topic from the FAQ below.');
    }
  } finally {
    isProcessing = false;
    messageInput.disabled = false;
    sendButton.disabled = false;
    messageInput.focus();
  }
}

messageForm.addEventListener('submit', (event) => {
  event.preventDefault();
  sendMessage(messageInput.value);
});

messageInput.addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && !event.shiftKey) {
    event.preventDefault();
    messageForm.requestSubmit();
  }
});

newChatButton.addEventListener('click', resetChat);
themeButton.addEventListener('click', () => {
  setDarkMode(!document.documentElement.classList.contains('dark'));
});

setDarkMode(getStoredTheme());
renderFaqTopics();
updateStatus(true);
void restoreAccount();
