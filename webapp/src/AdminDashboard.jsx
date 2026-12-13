import { useCallback, useEffect, useRef, useState } from 'react';
import { EmailAuthProvider, getIdToken, reauthenticateWithCredential } from 'firebase/auth';
import { resolveApiBaseUrl } from './apiBase.js';
import './admin.css';

const BACKEND = resolveApiBaseUrl(import.meta.env.DEV, import.meta.env.VITE_BACKEND_URL);
const ADMIN_NAV = ['Overview', 'Users', 'Knowledge Base', 'AI Analytics', 'Feedback', 'Reports', 'Announcements', 'Settings'];
const SUPER_NAV = ['Overview', 'Account Management', 'Administrators', 'Access Requests', 'Roles and Permissions', 'Feedback', 'Announcements', 'AI Configuration', 'System Health', 'Usage and Quotas', 'Security Events', 'Audit Logs', 'Reports', 'Data Management', 'Maintenance', 'System Settings'];

export default function AdminDashboard({ superAdmin, session, onLogout }) {
  const [section, setSection] = useState('Overview');
  const [overview, setOverview] = useState(null);
  const [analytics, setAnalytics] = useState(null);
  const [knowledgeStats, setKnowledgeStats] = useState(null);
  const [knowledgeError, setKnowledgeError] = useState('');
  const [knowledgeLoading, setKnowledgeLoading] = useState(false);
  const [health, setHealth] = useState(null);
  const [overviewError, setOverviewError] = useState('');
  const [healthError, setHealthError] = useState('');
  const [healthLoading, setHealthLoading] = useState(false);
  const [overviewUpdatedAt, setOverviewUpdatedAt] = useState(null);
  const [analyticsUpdatedAt, setAnalyticsUpdatedAt] = useState(null);
  const [overviewLoading, setOverviewLoading] = useState(false);
  const [online, setOnline] = useState(() => navigator.onLine);
  const [users, setUsers] = useState([]);
  const [announcements, setAnnouncements] = useState([]);
  const [feedback, setFeedback] = useState([]);
  const [feedbackCursor, setFeedbackCursor] = useState(null);
  const [feedbackSummary, setFeedbackSummary] = useState(null);
  const [feedbackSummaryError, setFeedbackSummaryError] = useState('');
  const [feedbackStartDate, setFeedbackStartDate] = useState(() => new Date(Date.now() - 29 * 86400000).toISOString().slice(0, 10));
  const [feedbackEndDate, setFeedbackEndDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [feedbackRating, setFeedbackRating] = useState('');
  const [feedbackSource, setFeedbackSource] = useState('');
  const [feedbackUid, setFeedbackUid] = useState('');
  const [appliedFeedbackUid, setAppliedFeedbackUid] = useState('');
  const [accessRequests, setAccessRequests] = useState([]);
  const [accessRequestCursor, setAccessRequestCursor] = useState(null);
  const [accessRequestStatus, setAccessRequestStatus] = useState('pending');
  const [governanceRows, setGovernanceRows] = useState([]);
  const [governanceCursor, setGovernanceCursor] = useState(null);
  const [declineReason, setDeclineReason] = useState('');
  const [announcementCursor, setAnnouncementCursor] = useState(null);
  const [announcementTitle, setAnnouncementTitle] = useState('');
  const [announcementBody, setAnnouncementBody] = useState('');
  const [cursor, setCursor] = useState(null);
  const [query, setQuery] = useState('');
  const [appliedQuery, setAppliedQuery] = useState('');
  const [roleFilter, setRoleFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [days, setDays] = useState(30);
  const [analyticsSource, setAnalyticsSource] = useState('');
  const [analyticsOutcome, setAnalyticsOutcome] = useState('');
  const [reportType, setReportType] = useState('ai_usage');
  const [reportStartDate, setReportStartDate] = useState(() => new Date(Date.now() - 29 * 86400000).toISOString().slice(0, 10));
  const [reportEndDate, setReportEndDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [reportLoading, setReportLoading] = useState(false);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [roleTarget, setRoleTarget] = useState(null);
  const [reauthPassword, setReauthPassword] = useState('');
  const [roleChanging, setRoleChanging] = useState(false);
  const roleDialogRef = useRef(null);
  const roleTriggerRef = useRef(null);
  const overviewController = useRef(null);
  const healthController = useRef(null);
  const overviewVersion = useRef(0);
  const nav = superAdmin ? SUPER_NAV : ADMIN_NAV;

  const api = useCallback(async (path, options = {}) => {
    const send = async forceRefresh => {
      const token = await getIdToken(session, forceRefresh);
      return fetch(`${BACKEND}${path}`, {
        ...options,
        headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json', ...options.headers },
      });
    };
    let response = await send(false);
    if (response.status === 401) response = await send(true);
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      const failure = new Error(body.detail || `Request failed (${response.status})`);
      failure.status = response.status;
      throw failure;
    }
    return body;
  }, [session]);

  const loadOverview = useCallback(async () => {
    overviewController.current?.abort();
    healthController.current?.abort();
    const overviewRequest = new AbortController();
    const healthRequest = new AbortController();
    overviewController.current = overviewRequest;
    healthController.current = healthRequest;
    const version = ++overviewVersion.current;
    setOverviewLoading(true);
    setOverviewError('');
    if (superAdmin) { setHealthError(''); setHealthLoading(true); }
    const overviewPath = section === 'AI Analytics'
      ? `/api/admin/analytics?days=${days}${analyticsSource ? `&source=${encodeURIComponent(analyticsSource)}` : ''}${analyticsOutcome ? `&outcome=${encodeURIComponent(analyticsOutcome)}` : ''}`
      : `/api/admin/overview?days=${days}`;
    const overviewTask = (async () => {
      let timedOut = false;
      const timer = setTimeout(() => { timedOut = true; overviewRequest.abort(new DOMException('Request timed out', 'TimeoutError')); }, 12000);
      try {
        const data = await api(overviewPath, { signal: overviewRequest.signal });
        if (version !== overviewVersion.current) return;
        if (section === 'AI Analytics') { setAnalytics(data); setAnalyticsUpdatedAt(new Date()); }
        else { setOverview(data); setOverviewUpdatedAt(new Date()); }
      } catch (e) {
        if (version === overviewVersion.current) setOverviewError(timedOut ? 'Dashboard request timed out.' : e.message || 'Dashboard data unavailable.');
      } finally {
        clearTimeout(timer);
        if (version === overviewVersion.current) setOverviewLoading(false);
      }
    })();
    const healthTask = superAdmin ? (async () => {
      let timedOut = false;
      const timer = setTimeout(() => { timedOut = true; healthRequest.abort(new DOMException('Health request timed out', 'TimeoutError')); }, 12000);
      try {
        const data = await api('/api/superadmin/health', { signal: healthRequest.signal });
        if (version === overviewVersion.current) setHealth(data);
      } catch (e) {
        if (version === overviewVersion.current) setHealthError(timedOut ? 'Health request timed out.' : e.message || 'System health unavailable.');
      } finally {
        clearTimeout(timer);
        if (version === overviewVersion.current) setHealthLoading(false);
      }
    })() : Promise.resolve();
    await Promise.all([overviewTask, healthTask]);
  }, [api, superAdmin, days, section, analyticsSource, analyticsOutcome]);

  const loadKnowledgeStats = useCallback(async () => {
    setKnowledgeLoading(true); setKnowledgeError('');
    try { setKnowledgeStats(await api('/api/admin/knowledge-stats')); }
    catch (e) { setKnowledgeError(e.message || 'Knowledge statistics unavailable.'); }
    finally { setKnowledgeLoading(false); }
  }, [api]);
  useEffect(() => { if (section === 'Knowledge Base') void loadKnowledgeStats(); }, [section, loadKnowledgeStats]);

  const loadUsers = useCallback(async (page = null) => {
    setLoading(true); setError('');
    try {
      const params = new URLSearchParams({ limit: '25' });
      if (page) params.set('page_token', page);
      if (appliedQuery) params.set('q', appliedQuery);
      if (section === 'Administrators') params.set('role', 'admin');
      else if (roleFilter) params.set('role', roleFilter);
      if (statusFilter) params.set('status', statusFilter);
      const data = await api(`/api/admin/users?${params}`);
      setUsers(data.items); setCursor(data.next_page_token);
    } catch (e) { setError(e.message); }
    finally { setLoading(false); }
  }, [api, appliedQuery, section, roleFilter, statusFilter]);

  const loadAnnouncements = useCallback(async (page = null) => {
    setLoading(true); setError('');
    try {
      const params = page ? `?page_token=${encodeURIComponent(page)}` : '';
      const data = await api(`/api/admin/announcements${params}`);
      setAnnouncements(data.items); setAnnouncementCursor(data.next_page_token);
    } catch (e) { setError(e.message); }
    finally { setLoading(false); }
  }, [api]);

  const loadFeedback = useCallback(async (page = null) => {
    setLoading(true); setError('');
    try {
      const params = new URLSearchParams({ limit: '25' });
      if (page) params.set('page_token', page);
      if (feedbackStartDate) params.set('start_date', feedbackStartDate);
      if (feedbackEndDate) params.set('end_date', feedbackEndDate);
      if (feedbackRating) params.set('rating', feedbackRating);
      if (feedbackSource) params.set('source', feedbackSource);
      if (appliedFeedbackUid) params.set('uid', appliedFeedbackUid);
      const summaryParams = new URLSearchParams({ start_date: feedbackStartDate, end_date: feedbackEndDate });
      const results = await Promise.allSettled([
        api(`/api/admin/feedback?${params}`),
        api(`/api/admin/feedback/summary?${summaryParams}`),
      ]);
      if (results[0].status === 'rejected') throw results[0].reason;
      setFeedback(results[0].value.items); setFeedbackCursor(results[0].value.next_page_token);
      if (results[1].status === 'fulfilled') {
        setFeedbackSummary(results[1].value);
        setFeedbackSummaryError('');
      } else {
        setFeedbackSummaryError(results[1].reason?.message || 'Feedback summary unavailable.');
      }
    } catch (e) { setError(e.message); }
    finally { setLoading(false); }
  }, [api, feedbackStartDate, feedbackEndDate, feedbackRating, feedbackSource, appliedFeedbackUid]);

  const exportFeedback = async () => {
    setError('');
    try {
      const params = new URLSearchParams({ start_date: feedbackStartDate, end_date: feedbackEndDate });
      if (feedbackRating) params.set('rating', feedbackRating);
      if (feedbackSource) params.set('source', feedbackSource);
      if (appliedFeedbackUid) params.set('uid', appliedFeedbackUid);
      const download = async forceRefresh => {
        const token = await getIdToken(session, forceRefresh);
        return fetch(`${BACKEND}/api/admin/feedback/export?${params}`, { headers: { Authorization: `Bearer ${token}` } });
      };
      let response = await download(false);
      if (response.status === 401) response = await download(true);
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw new Error(body.detail || `Export failed (${response.status})`);
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url; link.download = 'assistflow-feedback.csv'; link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      if (response.headers.get('X-Export-Truncated') === 'true') setError('Export is limited to the first 5,000 ratings. Narrow the date range to export the rest.');
    } catch (e) { setError(e.message); }
  };

  const exportReport = async () => {
    setReportLoading(true); setError('');
    try {
      const params = new URLSearchParams({ start_date: reportStartDate, end_date: reportEndDate });
      const download = async forceRefresh => {
        const token = await getIdToken(session, forceRefresh);
        return fetch(`${BACKEND}/api/admin/reports/${encodeURIComponent(reportType)}?${params}`, {
          headers: { Authorization: `Bearer ${token}` }, signal: AbortSignal.timeout(15000),
        });
      };
      let response = await download(false);
      if (response.status === 401) response = await download(true);
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw new Error(body.detail || `Report failed (${response.status})`);
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url; link.download = `assistflow-${reportType}-report.csv`; link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) { setError(e.message); }
    finally { setReportLoading(false); }
  };

  const printReport = async () => {
    const printWindow = window.open('', '_blank');
    if (!printWindow) { setError('Allow pop-ups to open the print-friendly report.'); return; }
    setReportLoading(true); setError('');
    try {
      const params = new URLSearchParams({ start_date: reportStartDate, end_date: reportEndDate, format: 'html' });
      const download = async forceRefresh => {
        const token = await getIdToken(session, forceRefresh);
        return fetch(`${BACKEND}/api/admin/reports/${encodeURIComponent(reportType)}?${params}`, {
          headers: { Authorization: `Bearer ${token}` }, signal: AbortSignal.timeout(15000),
        });
      };
      let response = await download(false);
      if (response.status === 401) response = await download(true);
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw new Error(body.detail || `Report failed (${response.status})`);
      }
      printWindow.document.open();
      printWindow.document.write(await response.text());
      printWindow.document.close();
    } catch (e) { printWindow.close(); setError(e.message); }
    finally { setReportLoading(false); }
  };

  const loadAccessRequests = useCallback(async (page = null) => {
    setLoading(true); setError('');
    try {
      const params = new URLSearchParams({ status: accessRequestStatus, limit: '25' });
      if (page) params.set('page_token', page);
      const data = await api(`/api/superadmin/access-requests?${params}`);
      setAccessRequests(data.items); setAccessRequestCursor(data.next_page_token);
    } catch (e) { setError(e.message); }
    finally { setLoading(false); }
  }, [api, accessRequestStatus]);

  const loadGovernanceRows = useCallback(async (sectionName, page = null) => {
    setLoading(true); setError('');
    try {
      const params = new URLSearchParams({ limit: '25' });
      if (page) params.set('page_token', page);
      const endpoint = sectionName === 'Audit Logs' ? 'audit-logs' : 'security-events';
      const data = await api(`/api/superadmin/${endpoint}?${params}`);
      setGovernanceRows(data.items); setGovernanceCursor(data.next_page_token);
    } catch (e) { setError(e.message); }
    finally { setLoading(false); }
  }, [api]);

  useEffect(() => {
    if (!['Overview', 'System Health', 'AI Analytics'].includes(section)) return undefined;
    if (document.visibilityState === 'visible' && navigator.onLine) void loadOverview();
    const refresh = () => {
      if (document.visibilityState === 'visible' && navigator.onLine) void loadOverview();
    };
    const refreshInterval = Math.min(60000, Math.max(30000, Number(import.meta.env.VITE_ADMIN_REFRESH_MS) || 45000));
    const interval = window.setInterval(refresh, refreshInterval);
    document.addEventListener('visibilitychange', refresh);
    window.addEventListener('focus', refresh);
    window.addEventListener('online', refresh);
    return () => {
      window.clearInterval(interval);
      document.removeEventListener('visibilitychange', refresh);
      window.removeEventListener('focus', refresh);
      window.removeEventListener('online', refresh);
      overviewController.current?.abort();
      healthController.current?.abort();
      overviewVersion.current += 1;
    };
  }, [section, loadOverview]);

  useEffect(() => () => {
    overviewController.current?.abort();
    healthController.current?.abort();
  }, [session?.uid]);
  useEffect(() => {
    const onlineHandler = () => setOnline(true);
    const offlineHandler = () => setOnline(false);
    window.addEventListener('online', onlineHandler);
    window.addEventListener('offline', offlineHandler);
    return () => {
      window.removeEventListener('online', onlineHandler);
      window.removeEventListener('offline', offlineHandler);
    };
  }, []);
  useEffect(() => { if (['Users', 'Account Management', 'Administrators', 'Roles and Permissions'].includes(section)) void loadUsers(); }, [section, loadUsers]);
  useEffect(() => { if (section === 'Announcements') void loadAnnouncements(); }, [section, loadAnnouncements]);
  useEffect(() => { if (section === 'Feedback') void loadFeedback(); }, [section, loadFeedback]);
  useEffect(() => { if (section === 'Access Requests' && superAdmin) void loadAccessRequests(); }, [section, superAdmin, loadAccessRequests]);
  useEffect(() => { if (['Audit Logs', 'Security Events'].includes(section) && superAdmin) void loadGovernanceRows(section); }, [section, superAdmin, loadGovernanceRows]);
  useEffect(() => {
    if (!roleTarget) {
      roleTriggerRef.current?.focus();
      return undefined;
    }
    const dialog = roleDialogRef.current;
    const onKeyDown = event => {
      if (event.key === 'Escape') { event.preventDefault(); setRoleTarget(null); return; }
      if (event.key !== 'Tab' || !dialog) return;
      const items = [...dialog.querySelectorAll('button:not([disabled]), input:not([disabled])')];
      if (!items.length) return;
      if (event.shiftKey && document.activeElement === items[0]) {
        event.preventDefault(); items.at(-1).focus();
      } else if (!event.shiftKey && document.activeElement === items.at(-1)) {
        event.preventDefault(); items[0].focus();
      }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [roleTarget]);

  const createAnnouncement = async (event, status) => {
    event.preventDefault(); setError('');
    if (!announcementTitle.trim() || !announcementBody.trim()) {
      setError('Title and message are required.'); return;
    }
    try {
      await api('/api/admin/announcements', { method: 'POST', body: JSON.stringify({ title: announcementTitle.trim(), body: announcementBody.trim(), status }) });
      setAnnouncementTitle(''); setAnnouncementBody('');
      await loadAnnouncements();
    } catch (e) { setError(e.message); }
  };

  const changeAnnouncementStatus = async (id, status) => {
    if (!window.confirm(`${status === 'published' ? 'Publish' : 'Unpublish'} this announcement?`)) return;
    setError('');
    try {
      await api(`/api/admin/announcements/${encodeURIComponent(id)}/status`, { method: 'PATCH', body: JSON.stringify({ status }) });
      await loadAnnouncements();
    } catch (e) { setError(e.message); }
  };

  const changeStatus = async (uid, status) => {
    if (!window.confirm(`${status === 'suspended' ? 'Suspend' : 'Reactivate'} this account?`)) return;
    try {
      await api(`/api/admin/users/${encodeURIComponent(uid)}/status`, { method: 'PATCH', body: JSON.stringify({ status }) });
      await Promise.all([loadUsers(), loadOverview()]);
    } catch (e) { setError(e.message); }
  };

  const changeRole = async (uid, role) => {
    setError('');
    roleTriggerRef.current = document.activeElement;
    setRoleTarget({ uid, role, action: 'role' });
    setReauthPassword('');
  };

  const decideAccessRequest = (uid, decision) => {
    setError(''); setDeclineReason(''); roleTriggerRef.current = document.activeElement;
    setRoleTarget({ uid, decision, role: 'admin', action: 'access-request' });
    setReauthPassword('');
  };

  const confirmRoleChange = async event => {
    event.preventDefault();
    if (!roleTarget || !session?.email) return;
    setRoleChanging(true); setError('');
    try {
      await reauthenticateWithCredential(session,
        EmailAuthProvider.credential(session.email, reauthPassword));
      if (roleTarget.action === 'access-request') {
        await api(`/api/superadmin/access-requests/${encodeURIComponent(roleTarget.uid)}`, {
          method: 'PATCH', body: JSON.stringify({ decision: roleTarget.decision,
            reason: roleTarget.decision === 'declined' ? declineReason.trim() : null }),
        });
      } else {
        await api(`/api/superadmin/users/${encodeURIComponent(roleTarget.uid)}/role`, {
          method: 'PATCH', body: JSON.stringify({ role: roleTarget.role }),
        });
      }
      setRoleTarget(null); setReauthPassword('');
      if (roleTarget.action === 'access-request') await loadAccessRequests();
      else await loadUsers();
      await loadOverview();
    } catch (e) { setError(e.code === 'auth/invalid-credential' ? 'Password was not accepted.' : e.message); }
    finally { setRoleChanging(false); }
  };

  const title = superAdmin ? 'Super Administrator' : 'Administrator';
  const activeDashboardData = section === 'AI Analytics' ? analytics : overview;
  const activeDashboardUpdatedAt = section === 'AI Analytics' ? analyticsUpdatedAt : overviewUpdatedAt;
  return <main className="admin-shell">
    <aside className="admin-sidebar">
      <a className="admin-brand" href="/chat"><img src="/bubble-logo.png" alt="" /> AssistFlow</a>
      <p className="admin-role">{title}</p>
      <a className="admin-chat-link" href="/chat">Open chatbot</a>
      <nav aria-label="Administration">
        {nav.map(item => <button key={item} className={section === item ? 'selected' : ''}
          onClick={() => setSection(item)}>{item}</button>)}
      </nav>
      <button className="admin-logout" onClick={onLogout}>Sign out</button>
    </aside>
    <section className="admin-content">
      <header className="admin-header"><div><p>AssistFlow management</p><h1>{section}</h1></div>
        <div className="admin-header-actions"><span>{session.email}</span>
          {['Overview', 'System Health', 'AI Analytics'].includes(section) && <button onClick={() => void loadOverview()} disabled={overviewLoading}>
            {overviewLoading ? 'Refreshing…' : 'Refresh'}
          </button>}</div></header>
      {error && <div className="admin-alert" role="alert">{error}</div>}
      {loading ? <div className="admin-state" role="status">Loading current data…</div> : null}
      {['Overview', 'System Health', 'AI Analytics'].includes(section) && <>
        {overviewLoading && !activeDashboardData && <div className="admin-state" role="status">Loading current data…</div>}
        {overviewError && <div className="admin-alert" role="alert">{activeDashboardData ? `Showing saved data. Refresh failed: ${overviewError}` : overviewError}</div>}
        {activeDashboardUpdatedAt && <p className="admin-note">{!online ? 'Offline — showing last successful data' : overviewLoading ? 'Refreshing data…' : overviewError ? 'Showing stale data' : 'Last updated'}: {activeDashboardUpdatedAt.toLocaleString()}</p>}
        {section === 'System Health' && superAdmin && <>
          {healthError && <div className="admin-alert" role="alert">{health ? `Health data may be stale. Refresh failed: ${healthError}` : healthError}</div>}
          {healthLoading && !health && !healthError && <div className="admin-state">Loading system health…</div>}
          {health && <div className="admin-grid">{Object.entries(health.services || {}).map(([name, service]) => <article className="admin-card" key={name}>
            <span>{name.replaceAll('_', ' ')}</span><strong className="health-state">{service?.status || 'unverified'}</strong>
            <small>{service?.source || ''}</small>
          </article>)}</div>}
        </>}
        {analytics && section === 'AI Analytics' && !superAdmin && <section className="admin-analytics">
          <div className="admin-analytics-filters">
            <label className="admin-range">Period <select value={days} onChange={event => setDays(Number(event.target.value))}>
              <option value={1}>Today</option><option value={7}>Last 7 days</option><option value={30}>Last 30 days</option><option value={90}>Last 90 days</option>
            </select></label>
            <label className="admin-range">Response source <select value={analyticsSource} onChange={event => { setAnalyticsSource(event.target.value); setAnalyticsOutcome(''); }}>
              <option value="">All sources</option><option value="rag">SOP grounded AI</option><option value="general">General AI</option>
              <option value="offline-cache">Backend offline cache</option><option value="fallback">Fallback</option>
              <option value="help">Help response</option><option value="scope">Scope response</option><option value="other">Other</option>
            </select></label>
            <label className="admin-range">Request outcome <select value={analyticsOutcome} onChange={event => { setAnalyticsOutcome(event.target.value); setAnalyticsSource(''); }}>
              <option value="">All outcomes</option><option value="success_rag">SOP grounded success</option>
              <option value="success_general">General AI success</option><option value="offline_cache">Offline cache</option>
              <option value="offline_fallback">Offline fallback</option><option value="internal_error">Internal error</option>
              <option value="provider_error">Provider error (including fallback)</option><option value="retrieval_error">Retrieval error (including fallback)</option>
              <option value="rate_limited">Rate limited</option><option value="capacity_rejected">Capacity rejected</option>
              <option value="timeout">Timeout</option><option value="cancelled">Cancelled</option>
            </select></label>
          </div>
          <div className="admin-grid">
            <Metric label="Requests in filter" value={analytics.totals?.requests} />
            <Metric label="Accepted requests" value={analytics.totals?.accepted} />
            <Metric label="Successful AI responses" value={analytics.totals?.successful_ai} />
            <Metric label="Failed requests" value={analytics.totals?.failed} />
            <Metric label="AI success rate" value={analytics.totals?.ai_success_rate == null ? 'No accepted requests' : `${analytics.totals.ai_success_rate}%`} />
            <Metric label="Offline fallback rate (period overall)" value={analytics.totals?.offline_fallback_rate == null ? 'No accepted requests' : `${analytics.totals.offline_fallback_rate}%`} />
            <Metric label="Average backend processing latency (period overall)" value={analytics.totals?.average_latency_ms == null ? 'Unavailable' : `${analytics.totals.average_latency_ms} ms`} />
            <Metric label="Average retrieval latency" value={analytics.totals?.retrieval?.average_ms == null ? 'Unavailable' : `${analytics.totals.retrieval.average_ms} ms`} />
            <Metric label="Average generation latency" value={analytics.totals?.generation?.average_ms == null ? 'Unavailable' : `${analytics.totals.generation.average_ms} ms`} />
            <Metric label="Median latency bucket upper bound (overall)" value={analytics.totals?.median_latency_upper_bound_ms == null ? 'Unavailable' : `${analytics.totals.median_latency_upper_bound_ms} ms`} />
            <Metric label="p95 latency bucket upper bound (overall)" value={analytics.totals?.p95_latency_upper_bound_ms == null ? 'Unavailable' : `${analytics.totals.p95_latency_upper_bound_ms} ms`} />
            <Metric label="Positive feedback rate (period overall)" value={analytics.totals?.positive_feedback_rate == null ? 'No verified feedback' : `${analytics.totals.positive_feedback_rate}%`} />
          </div>
          <div className="admin-analytics-columns">
            <article className="admin-card"><h2>Requests by day (UTC)</h2><div className="admin-bars">
              {(analytics.requests_by_day || []).map(row => <div key={row.date} title={row.available ? `${row.date}: ${row.requests} requests${row.schema_v2 ? ' (schema v2 events)' : ' (legacy/incomplete aggregate)'}` : `${row.date}: no metric record`}>
                <span style={{ height: row.available && row.requests > 0 ? `${100 * row.requests / Math.max(1, ...analytics.requests_by_day.map(day => day.requests || 0))}%` : '0%' }} />
              </div>)}
            </div><p>{analytics.window?.start} – {analytics.window?.end}; missing and legacy-incomplete days are identified in tooltips.</p></article>
            <article className="admin-card"><h2>Response sources</h2><AnalyticsBreakdown rows={analytics.response_sources} /></article>
            <article className="admin-card"><h2>Request outcomes</h2><AnalyticsBreakdown rows={analytics.outcomes} /></article>
            <article className="admin-card"><h2>Daily processing latency</h2><TrendBars rows={analytics.requests_by_day || []} field="average_latency_ms" suffix=" ms" /></article>
            <article className="admin-card"><h2>Positive feedback trend</h2><TrendBars rows={analytics.requests_by_day || []} field="positive_feedback" suffix=" ratings" /></article>
            <article className="admin-card"><h2>Negative feedback trend</h2><TrendBars rows={analytics.requests_by_day || []} field="negative_feedback" suffix=" ratings" /></article>
          </div>
          <p className="admin-note">End-to-end means ChatService processing time, not HTTP or browser-observed time. Retrieval and generation are independently timed for successful online pipeline stages only. Latency percentiles are histogram upper bounds. Latency and feedback trends are overall period metrics, even when a source/outcome filter is selected. Browser-local offline telemetry and common support categories are unavailable. Positive feedback measures satisfaction, not answer accuracy.</p>
        </section>}
        {overview && section === 'Overview' && (superAdmin ? <div className="admin-grid">
          <Metric label="Firestore profiles" value={overview.accounts?.firestore_profiles} />
          <Metric label="Firebase Auth accounts" value={overview.accounts?.firebase_auth_accounts ?? 'Unavailable — no bounded Auth aggregate'} />
          <Metric label="Verified profiles" value={overview.accounts?.verified} />
          <Metric label="Pending access requests" value={overview.accounts?.pending_access_requests} />
          <Metric label="Daily active users (24h)" value={overview.accounts?.daily_active_users} />
          <Metric label="Weekly active users (7d)" value={overview.accounts?.weekly_active_users} />
          <Metric label="Monthly active users (30d)" value={overview.accounts?.monthly_active_users} />
          <Metric label="Unique chatbot users (30d)" value={overview.accounts?.monthly_chatbot_users} />
          <Metric label="AI requests" value={overview.ai?.requests ?? 'Unavailable'} />
          <Metric label="Failed chatbot requests" value={overview.ai?.failed ?? 'Unavailable'} />
          <Metric label="Average recorded latency" value={overview.ai?.average_latency_ms == null ? 'Unavailable' : `${overview.ai.average_latency_ms} ms`} />
          <p className="admin-note">Account totals are Firestore profiles; active-user counts begin after activity tracking is deployed. AI counters use recorded UTC daily aggregates for {overview.window?.start} through {overview.window?.end}.</p>
        </div> : <div>
          <label className="admin-range">Reporting window <select value={days} onChange={e => setDays(Number(e.target.value))}>
            <option value={7}>Last 7 days</option><option value={30}>Last 30 days</option><option value={90}>Last 90 days</option>
          </select></label>
          <div className="admin-grid">
          <Metric label="Firestore profiles" value={overview.accounts?.firestore_profiles} />
          <Metric label="Completed registrations" value={overview.accounts?.completed_profiles} />
          <Metric label="Verified users" value={overview.accounts?.verified} />
          <Metric label="Unverified registrations" value={overview.accounts?.unverified} />
          <Metric label="Active accounts" value={overview.accounts?.active} />
          <Metric label="Suspended users" value={overview.accounts?.suspended} />
          <Metric label="Regular users" value={overview.accounts?.regular} />
          <Metric label="Administrators" value={overview.accounts?.administrators} />
          <Metric label="Super Administrators" value={overview.accounts?.super_administrators} />
          <Metric label="Pending access requests" value={overview.accounts?.pending_access_requests} />
          <Metric label="New registrations in period" value={overview.accounts?.new_registrations} />
          <Metric label="Daily active users (24h)" value={overview.accounts?.daily_active_users} />
          <Metric label="Weekly active users (7d)" value={overview.accounts?.weekly_active_users} />
          <Metric label="Monthly active users (30d)" value={overview.accounts?.monthly_active_users} />
          <Metric label="Unique chatbot users (30d)" value={overview.accounts?.monthly_chatbot_users} />
          <Metric label="Accepted chatbot requests" value={overview.ai?.accepted_requests ?? 'Unavailable'} />
          <Metric label="Successful AI responses" value={overview.ai?.successful ?? 'Unavailable'} />
          <Metric label="Failed chat requests" value={overview.ai?.failed ?? 'Unavailable'} />
          <Metric label="Backend offline-cache responses" value={overview.ai?.offline_cache ?? 'Unavailable'} />
          <Metric label="Backend offline fallbacks" value={overview.ai?.offline_fallback ?? 'Unavailable'} />
          <Metric label="Verified positive feedback rate" value={overview.ai?.positive_feedback_rate == null ? 'Unavailable' : `${overview.ai.positive_feedback_rate}%`} />
          <Metric label="Average response time" value={overview.ai?.average_latency_ms == null ? 'Unavailable' : `${overview.ai.average_latency_ms} ms`} />
          <Metric label="Median latency bucket upper bound" value={overview.ai?.median_latency_upper_bound_ms == null ? 'Unavailable' : `${overview.ai.median_latency_upper_bound_ms} ms`} />
          <Metric label="p95 latency bucket upper bound" value={overview.ai?.p95_latency_upper_bound_ms == null ? 'Unavailable' : `${overview.ai.p95_latency_upper_bound_ms} ms`} />
          <p className="admin-note">Account figures count Firestore profiles, not Firebase Auth accounts. Verified means server-recorded Firebase email verification and completed OTP. Activity tracking starts when this version is deployed and users return; it has no historical coverage. AI counts cover {overview.window?.start} through {overview.window?.end} UTC; {overview.metric_completeness?.schema_v2_days || 0} of {overview.window?.days} days use schema v2 atomic request events. Pending local metric events: {overview.metric_completeness?.outbox?.pending_events ?? 'unavailable'}; cross-restart recovery requires a persistent outbox path. Positive feedback is satisfaction, not AI accuracy.</p>
          </div>
          {overview.ai?.requests != null && <section className="admin-chart" aria-label="Accepted chatbot requests by day"><h2>Accepted chatbot requests by day</h2><div className="admin-bars">
            {overview.requests_by_day.map(row => <div key={row.date}
              title={row.available ? `${row.date}: ${row.requests} accepted requests${row.schema_v2 ? ' (schema v2 events)' : ' (legacy/incomplete aggregate)'}` : `${row.date}: no metric record`}>
              <span style={{ height: row.available && row.requests > 0
                ? `${100 * row.requests / Math.max(1, ...overview.requests_by_day.map(day => day.requests || 0))}%` : '0%' }} />
            </div>)}
          </div><p>{overview.window?.start} – {overview.window?.end} UTC</p></section>}
        </div>)}
      </>}
      {!loading && ['Users', 'Account Management', 'Administrators', 'Roles and Permissions'].includes(section) && <section className="admin-users">
        <form className="admin-search" onSubmit={e => { e.preventDefault(); const next = query.trim(); if (next === appliedQuery) void loadUsers(); else setAppliedQuery(next); }}>
          <label htmlFor="user-search">{section === 'Administrators' ? 'Search administrator names or email prefixes' : 'Search names or email prefixes across accounts'}</label><input id="user-search" value={query} onChange={e => setQuery(e.target.value)} />
          {superAdmin && section !== 'Administrators' && <label htmlFor="user-role-filter">Role
            <select id="user-role-filter" value={roleFilter} onChange={event => setRoleFilter(event.target.value)}>
              <option value="">All roles</option><option value="user">User</option><option value="admin">Administrator</option><option value="superadmin">Super Administrator</option>
            </select>
          </label>}
          <label htmlFor="user-status-filter">Status
            <select id="user-status-filter" value={statusFilter} onChange={event => setStatusFilter(event.target.value)}>
              <option value="">All statuses</option><option value="active">Active</option><option value="suspended">Suspended</option>
            </select>
          </label>
          <button type="submit">Search</button>
        </form>
        {users.length ? <div className="admin-table-wrap"><table><thead><tr><th>Account</th><th>Role</th><th>Status</th>{section === 'Administrators' && <><th>Verification</th><th>Appointed</th><th>Last successful login</th><th>Last activity</th></>}<th>Action</th></tr></thead><tbody>
          {users.map(user => <tr key={user.uid}><td>{user.full_name || user.email}<small>{user.email}</small></td><td>{user.role}</td><td>{user.status}</td>
            {section === 'Administrators' && <><td>{user.email_verified && user.otp_verified ? 'Verified' : 'Unverified'}</td>
              <td>{user.admin_appointed_at ? new Date(user.admin_appointed_at).toLocaleDateString() : 'Unavailable'}</td>
              <td>{user.last_login_at ? new Date(user.last_login_at).toLocaleString() : 'Unavailable'}</td>
              <td>{user.last_activity_at ? new Date(user.last_activity_at).toLocaleString() : 'Unavailable'}</td></>}
            <td>{user.role.toLowerCase().replaceAll(' ', '') === 'user' && <button onClick={() => changeStatus(user.uid, user.status === 'suspended' ? 'active' : 'suspended')}>{user.status === 'suspended' ? 'Reactivate' : 'Suspend'}</button>}{' '}
              {superAdmin && ['user', 'admin'].includes(user.role.toLowerCase().replaceAll(' ', '')) && user.status === 'active' &&
                <button onClick={() => changeRole(user.uid, user.role.toLowerCase() === 'admin' ? 'user' : 'admin')}>
                  {user.role.toLowerCase() === 'admin' ? 'Remove admin' : 'Make admin'}
                </button>}</td></tr>)}
        </tbody></table></div> : !loading && <div className="admin-state">No matching accounts.</div>}
        {cursor && <button className="admin-next" onClick={() => loadUsers(cursor)}>Next page</button>}
      </section>}
      {!loading && section === 'Access Requests' && superAdmin && <section className="admin-users">
        <label className="admin-range" htmlFor="access-request-status">Request status
          <select id="access-request-status" value={accessRequestStatus} onChange={event => setAccessRequestStatus(event.target.value)}>
            <option value="pending">Pending</option><option value="approved">Approved</option>
            <option value="declined">Declined</option><option value="cancelled">Cancelled</option>
          </select>
        </label>
        {accessRequests.length ? <div className="admin-table-wrap"><table>
          <thead><tr><th>Account</th><th>Requested access</th><th>Status</th><th>Submitted</th><th>Action</th></tr></thead>
          <tbody>{accessRequests.map(item => <tr key={item.uid}>
            <td>{item.email}<small>{item.uid}</small></td>
            <td>{item.requested_access_type}</td><td>{item.status}</td>
            <td>{item.created_at ? new Date(item.created_at).toLocaleString() : 'Unavailable'}</td>
            <td>{item.status === 'pending' && <>
              {item.requested_access_type === 'admin'
                ? <button onClick={() => decideAccessRequest(item.uid, 'approved')}>Approve Admin</button>
                : <span className="admin-note">Super Admin requests require trusted server provisioning.</span>}{' '}
              <button onClick={() => decideAccessRequest(item.uid, 'declined')}>Decline</button>
            </>}</td>
          </tr>)}</tbody>
        </table></div> : <div className="admin-state">No {accessRequestStatus} access requests.</div>}
        {accessRequestCursor && <button className="admin-next" onClick={() => loadAccessRequests(accessRequestCursor)}>Next page</button>}
      </section>}
      {!loading && section === 'Announcements' && <section className="admin-users">
        <form className="admin-announcement-form" onSubmit={e => createAnnouncement(e, 'draft')}>
          <label htmlFor="announcement-title">Title</label>
          <input id="announcement-title" maxLength={120} required value={announcementTitle} onChange={e => setAnnouncementTitle(e.target.value)} />
          <label htmlFor="announcement-body">Message</label>
          <textarea id="announcement-body" maxLength={2000} required rows={4} value={announcementBody} onChange={e => setAnnouncementBody(e.target.value)} />
          <div><button type="submit">Save draft</button> <button type="button" onClick={e => createAnnouncement(e, 'published')}>Publish</button></div>
        </form>
        {announcements.length ? <div className="admin-announcement-list">
          {announcements.map(item => <article key={item.id} className="admin-announcement">
            <div><h2>{item.title}</h2><span>{item.status}</span></div>
            <p>{item.body}</p>
            <button onClick={() => changeAnnouncementStatus(item.id, item.status === 'published' ? 'draft' : 'published')}>
              {item.status === 'published' ? 'Unpublish' : 'Publish'}
            </button>
          </article>)}
        </div> : <div className="admin-state">No announcements yet.</div>}
        {announcementCursor && <button className="admin-next" onClick={() => loadAnnouncements(announcementCursor)}>Next page</button>}
      </section>}
      {!loading && section === 'Knowledge Base' && <section className="admin-grid">
        {knowledgeError && <div className="admin-alert" role="alert">{knowledgeStats ? `Showing saved data. Refresh failed: ${knowledgeError}` : knowledgeError}</div>}
        {knowledgeLoading && !knowledgeStats && <div className="admin-state" role="status">Loading knowledge index…</div>}
        {knowledgeStats && <>
          <Metric label="Active Chroma collection" value={knowledgeStats.active_collection} />
          <Metric label="Indexed chunks" value={knowledgeStats.indexed_chunks} />
          <Metric label="Indexed documents" value={knowledgeStats.documents ?? 'Unavailable'} />
          <article className="admin-card"><h2>Index availability</h2><p>{knowledgeStats.availability}</p><small>{knowledgeStats.document_count_reason}</small><p>Measured {new Date(knowledgeStats.measured_at).toLocaleString()}</p></article>
        </>}
        <p className="admin-note">Chunk count is read from the active Chroma collection. Document count, draft/published state, indexing jobs, and categories are unavailable because the current ingestion pipeline does not persist trusted document-level metadata. The active collection is not modified by this view.</p>
        <button type="button" onClick={() => void loadKnowledgeStats()} disabled={knowledgeLoading}>{knowledgeLoading ? 'Refreshing…' : 'Refresh knowledge statistics'}</button>
      </section>}
      {!loading && section === 'Reports' && <section className="admin-users">
        <p className="admin-note">Reports use UTC date boundaries and bounded 90-day queries. User reports are aggregate only. Feedback exports omit prompts and replies; Administrative Activity is Super Admin restricted.</p>
        <form className="admin-search admin-feedback-filters" onSubmit={event => { event.preventDefault(); void exportReport(); }}>
          <label>Report<select value={reportType} onChange={event => setReportType(event.target.value)}>
            <option value="users">User statistics</option><option value="ai_usage">AI usage</option>
            <option value="latency">Response latency</option><option value="feedback">Feedback</option>
            <option value="offline_usage">Offline usage</option><option value="knowledge">Knowledge base</option>
            {superAdmin && <option value="admin_activity">Administrative activity</option>}
          </select></label>
          <label>From (UTC)<input type="date" required value={reportStartDate} onChange={event => setReportStartDate(event.target.value)} /></label>
          <label>Through (UTC)<input type="date" required value={reportEndDate} onChange={event => setReportEndDate(event.target.value)} /></label>
          <button type="submit" disabled={reportLoading}>{reportLoading ? 'Generating…' : 'Download CSV'}</button>
          <button type="button" onClick={() => void printReport()} disabled={reportLoading}>Print-friendly view</button>
        </form>
        <p className="admin-note">The Knowledge Base report will identify document-level metrics as unavailable until trusted document metadata is configured.</p>
      </section>}
      {!loading && section === 'Feedback' && <section className="admin-users">
        <p className="admin-note">One recorded rating per signed chat response. Prompt and reply text are excluded.</p>
        {feedbackSummaryError && <div className="admin-alert" role="alert">{feedbackSummary ? `Showing saved summary. Refresh failed: ${feedbackSummaryError}` : feedbackSummaryError}</div>}
        {feedbackSummary && <div className="admin-grid">
          <Metric label="Positive verified ratings (period)" value={feedbackSummary.positive} />
          <Metric label="Negative verified ratings (period)" value={feedbackSummary.negative} />
          <Metric label="Total verified ratings (period)" value={feedbackSummary.total_verified_ratings} />
          <Metric label="Positive feedback rate (period)" value={feedbackSummary.positive_rate == null ? 'No verified feedback' : `${feedbackSummary.positive_rate}%`} />
          <article className="admin-card"><h2>Ratings by response source</h2>{Object.entries(feedbackSummary.response_source_breakdown || {}).map(([source, ratings]) => <p key={source}>{source.replaceAll('_', ' ')}: {ratings.positive} positive, {ratings.negative} negative</p>)}</article>
          <p className="admin-note">Summary covers the whole selected UTC date range, independent of table filters. Source breakdown covers ratings recorded after the source counters were deployed; historical source attribution is incomplete. Feedback measures satisfaction, not answer accuracy.</p>
        </div>}
        <form className="admin-search admin-feedback-filters" onSubmit={event => {
          event.preventDefault();
          const next = feedbackUid.trim();
          if (next) { setFeedbackRating(''); setFeedbackSource(''); }
          if (next === appliedFeedbackUid) void loadFeedback(); else setAppliedFeedbackUid(next);
        }}>
          <label>From (UTC)<input type="date" value={feedbackStartDate} onChange={event => setFeedbackStartDate(event.target.value)} /></label>
          <label>Through (UTC)<input type="date" value={feedbackEndDate} onChange={event => setFeedbackEndDate(event.target.value)} /></label>
          <label>Rating<select value={feedbackRating} onChange={event => { setFeedbackRating(event.target.value); if (event.target.value) { setFeedbackSource(''); setFeedbackUid(''); setAppliedFeedbackUid(''); } }}>
            <option value="">All ratings</option><option value="1">Positive</option><option value="2">Negative</option>
          </select></label>
          <label>Source<select value={feedbackSource} onChange={event => { setFeedbackSource(event.target.value); if (event.target.value) { setFeedbackRating(''); setFeedbackUid(''); setAppliedFeedbackUid(''); } }}>
            <option value="">All sources</option><option value="rag">SOP grounded AI</option><option value="general">General AI</option>
            <option value="offline-cache">Offline cache</option><option value="fallback">Fallback</option><option value="help">Help</option><option value="scope">Scope</option>
          </select></label>
          <label>Exact account UID<input value={feedbackUid} onChange={event => setFeedbackUid(event.target.value)} /></label>
          <button type="submit">Apply filters</button>
          <button type="button" onClick={() => void exportFeedback()} disabled={!feedbackStartDate || !feedbackEndDate}>Export CSV</button>
        </form>
        {feedback.length ? <div className="admin-table-wrap"><table><thead><tr><th>Date (UTC)</th><th>Rating</th><th>Source</th><th>Account UID</th></tr></thead><tbody>
          {feedback.map(item => <tr key={item.id}><td>{item.created_at ? new Date(item.created_at).toLocaleString(undefined, { timeZone: 'UTC' }) : 'Unavailable'}</td>
            <td>{item.rating === 1 ? 'Positive' : 'Negative'}</td><td>{item.source}</td><td>{item.uid}</td></tr>)}
        </tbody></table></div> : <div className="admin-state">No verified feedback recorded.</div>}
        {feedbackCursor && <button className="admin-next" onClick={() => loadFeedback(feedbackCursor)}>Next page</button>}
      </section>}
      {!loading && ['Audit Logs', 'Security Events'].includes(section) && superAdmin && <section className="admin-users">
        <p className="admin-note">Sensitive prompt and credential fields are excluded. Metadata is allowlisted and sanitized.</p>
        {governanceRows.length ? <div className="admin-table-wrap"><table><thead><tr>
          <th>Time</th><th>Action</th><th>Actor</th><th>Target</th><th>Outcome</th><th>Request ID</th>
        </tr></thead><tbody>{governanceRows.map(row => <tr key={row.id}>
          <td>{row.timestamp ? new Date(row.timestamp).toLocaleString() : 'Unavailable'}</td>
          <td>{row.action || row.type || 'Event'}</td><td>{row.actor_uid || 'System'}<small>{row.actor_role || ''}</small></td>
          <td>{row.target_uid || row.target_resource || 'Unavailable'}</td><td>{row.outcome || 'Unavailable'}</td>
          <td>{row.request_id || 'Unavailable'}</td>
        </tr>)}</tbody></table></div> : <div className="admin-state">No {section.toLowerCase()} recorded.</div>}
        {governanceCursor && <button className="admin-next" onClick={() => loadGovernanceRows(section, governanceCursor)}>Next page</button>}
      </section>}
      {!loading && !['Overview', 'System Health', 'AI Analytics', 'Users', 'Account Management', 'Administrators', 'Access Requests', 'Roles and Permissions', 'Announcements', 'Reports', 'Feedback', 'Audit Logs', 'Security Events'].includes(section) &&
        <div className="admin-state">This module is not connected to a backend data source yet.</div>}
    </section>
    {roleTarget && <div className="admin-modal-backdrop">
      <section ref={roleDialogRef} className="admin-reauth-dialog" role="dialog" aria-modal="true" aria-labelledby="role-change-title" tabIndex={-1}>
        <h2 id="role-change-title">{roleTarget.action === 'access-request' ? `Confirm ${roleTarget.decision} decision` : 'Confirm administrator change'}</h2>
        <p>Re-enter your password to verify your recent sign-in before this privileged action.</p>
        <form onSubmit={confirmRoleChange}>
          {roleTarget.action === 'access-request' && roleTarget.decision === 'declined' && <>
            <label htmlFor="access-decline-reason">Reason for declining</label>
            <textarea id="access-decline-reason" required minLength={3} maxLength={500} rows={3}
              value={declineReason} onChange={event => setDeclineReason(event.target.value)} />
          </>}
          <label htmlFor="role-reauth-password">Your password</label>
          <input id="role-reauth-password" type="password" required autoComplete="current-password"
            autoFocus value={reauthPassword} onChange={event => setReauthPassword(event.target.value)} />
          <div className="admin-dialog-actions">
            <button type="button" disabled={roleChanging} onClick={() => setRoleTarget(null)}>Cancel</button>
            <button type="submit" disabled={roleChanging || (roleTarget.action === 'access-request' && roleTarget.decision === 'declined' && !declineReason.trim())}>
              {roleChanging ? 'Saving…' : roleTarget.action === 'access-request' ? `Confirm ${roleTarget.decision}` : 'Confirm change'}
            </button>
          </div>
        </form>
      </section>
    </div>}
  </main>;
}

function Metric({ label, value }) {
  return <article className="admin-card"><span>{label}</span><strong>{value ?? 'Unavailable'}</strong></article>;
}

function AnalyticsBreakdown({ rows = {} }) {
  const entries = Object.entries(rows).filter(([, value]) => Number(value) > 0);
  if (!entries.length) return <p className="admin-state">No recorded activity.</p>;
  const maximum = Math.max(...entries.map(([, value]) => Number(value)));
  return <ul className="admin-analytics-breakdown">{entries.map(([name, value]) => <li key={name}>
    <span>{name.replaceAll('_', ' ')}</span><strong>{value}</strong>
    <meter min="0" max={maximum} value={Number(value)} aria-label={`${name.replaceAll('_', ' ')}: ${value}`} />
  </li>)}</ul>;
}

function TrendBars({ rows, field, suffix }) {
  const values = rows.map(row => row[field] == null ? null : Number(row[field])).filter(Number.isFinite);
  const maximum = Math.max(0, ...values);
  return <div className="admin-trend-bars">{rows.map(row => {
    const value = row[field] == null ? null : Number(row[field]);
    const available = row.available && Number.isFinite(value);
    return <div key={row.date} title={available ? `${row.date}: ${value}${suffix}${row.schema_v2 ? '' : ' (legacy/incomplete)'}` : `${row.date}: unavailable`}>
      <span style={{ height: available && value > 0 ? `${100 * value / Math.max(1, maximum)}%` : '0%' }} />
    </div>;
  })}</div>;
}
