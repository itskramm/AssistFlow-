import { useCallback, useEffect, useRef, useState } from 'react';
import { EmailAuthProvider, getIdToken, reauthenticateWithCredential } from 'firebase/auth';
import { resolveApiBaseUrl } from './apiBase.js';
import './admin.css';

const BACKEND = resolveApiBaseUrl(import.meta.env.DEV, import.meta.env.VITE_BACKEND_URL);
const ADMIN_NAV = ['Overview', 'Users', 'Knowledge Base', 'AI Analytics', 'Feedback', 'Reports', 'Announcements', 'Settings'];
const SUPER_NAV = ['Overview', 'Account Management', 'Administrators', 'Access Requests', 'Roles and Permissions', 'Feedback', 'Announcements', 'AI Configuration', 'System Health', 'Usage and Quotas', 'Security Events', 'Audit Logs', 'Data Management', 'Maintenance', 'System Settings'];

export default function AdminDashboard({ superAdmin, session, onLogout }) {
  const [section, setSection] = useState('Overview');
  const [overview, setOverview] = useState(null);
  const [users, setUsers] = useState([]);
  const [announcements, setAnnouncements] = useState([]);
  const [feedback, setFeedback] = useState([]);
  const [feedbackCursor, setFeedbackCursor] = useState(null);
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
  const [days, setDays] = useState(30);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [roleTarget, setRoleTarget] = useState(null);
  const [reauthPassword, setReauthPassword] = useState('');
  const [roleChanging, setRoleChanging] = useState(false);
  const roleDialogRef = useRef(null);
  const roleTriggerRef = useRef(null);
  const nav = superAdmin ? SUPER_NAV : ADMIN_NAV;

  const api = useCallback(async (path, options = {}) => {
    const token = await getIdToken(session);
    const response = await fetch(`${BACKEND}${path}`, {
      ...options,
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json', ...options.headers },
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.detail || `Request failed (${response.status})`);
    return body;
  }, [session]);

  const loadOverview = useCallback(async () => {
    setLoading(true); setError('');
    try {
      const usage = await api(`/api/admin/overview?days=${days}`);
      const data = superAdmin ? { ...usage, ...(await api('/api/superadmin/health')) } : usage;
      setOverview(data);
    } catch (e) { setError(e.message); }
    finally { setLoading(false); }
  }, [api, superAdmin, days]);

  const loadUsers = useCallback(async (page = null) => {
    setLoading(true); setError('');
    try {
      const params = new URLSearchParams({ limit: '25' });
      if (page) params.set('page_token', page);
      if (query.trim()) params.set('q', query.trim());
      const data = await api(`/api/admin/users?${params}`);
      setUsers(data.items); setCursor(data.next_page_token);
    } catch (e) { setError(e.message); }
    finally { setLoading(false); }
  }, [api, query]);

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
      const params = page ? `?page_token=${encodeURIComponent(page)}` : '';
      const data = await api(`/api/admin/feedback${params}`);
      setFeedback(data.items); setFeedbackCursor(data.next_page_token);
    } catch (e) { setError(e.message); }
    finally { setLoading(false); }
  }, [api]);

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

  useEffect(() => { if (section === 'Overview' || section === 'System Health') void loadOverview(); }, [section, loadOverview]);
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
      await loadUsers();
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
    } catch (e) { setError(e.code === 'auth/invalid-credential' ? 'Password was not accepted.' : e.message); }
    finally { setRoleChanging(false); }
  };

  const title = superAdmin ? 'Super Administrator' : 'Administrator';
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
        <span>{session.email}</span></header>
      {error && <div className="admin-alert" role="alert">{error}</div>}
      {loading ? <div className="admin-state" role="status">Loading current data…</div> : null}
      {!loading && (section === 'Overview' || section === 'System Health') && overview && (
        superAdmin ? <div className="admin-grid">
          <Metric label="Total accounts" value={overview.accounts?.total} />
          <Metric label="Total AI requests" value={overview.ai?.requests ?? 'Unavailable'} />
          <Metric label="Failed chat requests" value={overview.ai?.failed ?? 'Unavailable'} />
          <Metric label="Average response time" value={overview.ai?.average_latency_ms == null ? 'Unavailable' : `${overview.ai.average_latency_ms} ms`} />
          {Object.entries(overview.services || {}).map(([name, service]) => <article className="admin-card" key={name}>
            <span>{name.replaceAll('_', ' ')}</span><strong className="health-state">{service?.status || 'unverified'}</strong>
            <small>{service?.source || ''}</small>
          </article>)}
          <p className="admin-note">AI counts cover {overview.window?.start} through {overview.window?.end} UTC. Only FastAPI and Firestore are measured by the health endpoint; other integrations are unverified.</p>
        </div> : <div>
          <label className="admin-range">Reporting window <select value={days} onChange={e => setDays(Number(e.target.value))}>
            <option value={7}>Last 7 days</option><option value={30}>Last 30 days</option><option value={90}>Last 90 days</option>
          </select></label>
          <div className="admin-grid">
          <Metric label="Total registered users" value={overview.accounts?.total} />
          <Metric label="Verified users" value="Unavailable — verification is not reconciled" />
          <Metric label="Suspended users" value={overview.accounts?.suspended} />
          <Metric label="AI requests" value={overview.ai?.requests ?? 'Unavailable'} />
          <Metric label="Successful AI responses" value={overview.ai?.successful ?? 'Unavailable'} />
          <Metric label="Failed chat requests" value={overview.ai?.failed ?? 'Unavailable'} />
          <Metric label="Verified positive feedback rate" value={overview.ai?.positive_feedback_rate == null ? 'Unavailable' : `${overview.ai.positive_feedback_rate}%`} />
          <Metric label="Average response time" value={overview.ai?.average_latency_ms == null ? 'Unavailable' : `${overview.ai.average_latency_ms} ms`} />
          <p className="admin-note">Account counts are current Firestore totals. AI counts cover {overview.window?.start} through {overview.window?.end} UTC. Verified positive feedback rate is positive ratings divided by response-bound ratings in that period; it is not AI accuracy.</p>
          </div>
          {overview.ai?.requests != null && <section className="admin-chart" aria-label="AI requests by day"><h2>AI requests by day</h2><div className="admin-bars">
            {overview.requests_by_day.map(row => <div key={row.date}
              title={row.available ? `${row.date}: ${row.requests} requests` : `${row.date}: no metric record`}>
              <span style={{ height: row.available && row.requests > 0
                ? `${100 * row.requests / Math.max(1, ...overview.requests_by_day.map(day => day.requests || 0))}%` : '0%' }} />
            </div>)}
          </div><p>{overview.window?.start} – {overview.window?.end} UTC</p></section>}
        </div>
      )}
      {!loading && ['Users', 'Account Management', 'Administrators', 'Roles and Permissions'].includes(section) && <section className="admin-users">
        <form className="admin-search" onSubmit={e => { e.preventDefault(); void loadUsers(); }}>
          <label htmlFor="user-search">Search names or email prefixes across accounts</label><input id="user-search" value={query} onChange={e => setQuery(e.target.value)} />
          <button type="submit">Search</button>
        </form>
        {users.length ? <div className="admin-table-wrap"><table><thead><tr><th>Account</th><th>Role</th><th>Status</th><th>Action</th></tr></thead><tbody>
          {users.map(user => <tr key={user.uid}><td>{user.full_name || user.email}<small>{user.email}</small></td><td>{user.role}</td><td>{user.status}</td>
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
      {!loading && section === 'Feedback' && <section className="admin-users">
        <p className="admin-note">One recorded rating per signed chat response. Prompt and reply text are excluded.</p>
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
      {!loading && !['Overview', 'System Health', 'Users', 'Account Management', 'Administrators', 'Access Requests', 'Roles and Permissions', 'Announcements', 'Feedback', 'Audit Logs', 'Security Events'].includes(section) &&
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
