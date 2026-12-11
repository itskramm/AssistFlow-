import { useCallback, useEffect, useState } from 'react';
import { getIdToken } from 'firebase/auth';
import './admin.css';

const BACKEND = import.meta.env.VITE_BACKEND_URL || 'https://assistflow-backend-ctbq.onrender.com';
const ADMIN_NAV = ['Overview', 'Users', 'Knowledge Base', 'AI Analytics', 'Feedback', 'Reports', 'Announcements', 'Settings'];
const SUPER_NAV = ['Overview', 'Account Management', 'Administrators', 'Roles and Permissions', 'Feedback', 'Announcements', 'AI Configuration', 'System Health', 'Usage and Quotas', 'Security Events', 'Audit Logs', 'Data Management', 'Maintenance', 'System Settings'];

export default function AdminDashboard({ superAdmin, session, onLogout }) {
  const [section, setSection] = useState('Overview');
  const [overview, setOverview] = useState(null);
  const [users, setUsers] = useState([]);
  const [announcements, setAnnouncements] = useState([]);
  const [feedback, setFeedback] = useState([]);
  const [feedbackCursor, setFeedbackCursor] = useState(null);
  const [announcementCursor, setAnnouncementCursor] = useState(null);
  const [announcementTitle, setAnnouncementTitle] = useState('');
  const [announcementBody, setAnnouncementBody] = useState('');
  const [cursor, setCursor] = useState(null);
  const [query, setQuery] = useState('');
  const [days, setDays] = useState(30);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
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

  useEffect(() => { if (section === 'Overview' || section === 'System Health') void loadOverview(); }, [section, loadOverview]);
  useEffect(() => { if (['Users', 'Account Management', 'Administrators', 'Roles and Permissions'].includes(section)) void loadUsers(); }, [section, loadUsers]);
  useEffect(() => { if (section === 'Announcements') void loadAnnouncements(); }, [section, loadAnnouncements]);
  useEffect(() => { if (section === 'Feedback') void loadFeedback(); }, [section, loadFeedback]);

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
    if (!window.confirm(`${role === 'admin' ? 'Appoint this account as an administrator' : 'Remove administrator access'}?`)) return;
    try {
      await api(`/api/superadmin/users/${encodeURIComponent(uid)}/role`, { method: 'PATCH', body: JSON.stringify({ role }) });
      await loadUsers();
    } catch (e) { setError(e.message); }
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
          {Object.entries(overview.services || {}).map(([name, status]) => <article className="admin-card" key={name}>
            <span>{name.replaceAll('_', ' ')}</span><strong className="health-state">{status}</strong>
          </article>)}
          <p className="admin-note">AI counts cover {overview.window?.start} through {overview.window?.end} UTC. Only FastAPI and Firestore are measured by the health endpoint; other integrations are unverified.</p>
        </div> : <div>
          <label className="admin-range">Reporting window <select value={days} onChange={e => setDays(Number(e.target.value))}>
            <option value={7}>Last 7 days</option><option value={30}>Last 30 days</option><option value={90}>Last 90 days</option>
          </select></label>
          <div className="admin-grid">
          <Metric label="Total registered users" value={overview.accounts?.total} />
          <Metric label="Verified users" value="Unavailable" />
          <Metric label="Suspended users" value={overview.accounts?.suspended} />
          <Metric label="AI requests" value={overview.ai?.requests ?? 'Unavailable'} />
          <Metric label="Successful AI responses" value={overview.ai?.successful ?? 'Unavailable'} />
          <Metric label="Failed chat requests" value={overview.ai?.failed ?? 'Unavailable'} />
          <Metric label="Verified positive feedback rate" value={overview.ai?.positive_feedback_rate == null ? 'Unavailable' : `${overview.ai.positive_feedback_rate}%`} />
          <Metric label="Average response time" value={overview.ai?.average_latency_ms == null ? 'Unavailable' : `${overview.ai.average_latency_ms} ms`} />
          <p className="admin-note">Account counts are current Firestore totals. AI counts cover {overview.window?.start} through {overview.window?.end} UTC. Verified positive feedback rate is positive ratings divided by response-bound ratings in that period; it is not AI accuracy.</p>
          </div>
          {overview.ai?.requests != null && <section className="admin-chart" aria-label="AI requests by day"><h2>AI requests by day</h2><div className="admin-bars">
            {overview.requests_by_day.map(row => <div key={row.date} title={`${row.date}: ${row.requests} requests`}>
              <span style={{ height: `${Math.max(2, 100 * row.requests / Math.max(1, ...overview.requests_by_day.map(day => day.requests)))}%` }} />
            </div>)}
          </div><p>{overview.window?.start} – {overview.window?.end} UTC</p></section>}
        </div>
      )}
      {!loading && ['Users', 'Account Management', 'Administrators', 'Roles and Permissions'].includes(section) && <section className="admin-users">
        <form className="admin-search" onSubmit={e => { e.preventDefault(); void loadUsers(); }}>
          <label htmlFor="user-search">Filter current page by name or email</label><input id="user-search" value={query} onChange={e => setQuery(e.target.value)} />
          <button type="submit">Search</button>
        </form>
        {users.length ? <div className="admin-table-wrap"><table><thead><tr><th>Account</th><th>Role</th><th>Access request</th><th>Status</th><th>Action</th></tr></thead><tbody>
          {users.map(user => <tr key={user.uid}><td>{user.full_name || user.email}<small>{user.email}</small></td><td>{user.role}</td>
            <td>{user.access_request_status === 'pending' ? `${user.requested_access_type} (pending)` : user.access_request_status === 'approved' ? `${user.requested_access_type} (approved)` : user.access_request_status === 'declined' ? `${user.requested_access_type} (declined)` : '—'}</td><td>{user.status}</td>
            <td>{user.role.toLowerCase().replaceAll(' ', '') === 'user' && <button onClick={() => changeStatus(user.uid, user.status === 'suspended' ? 'active' : 'suspended')}>{user.status === 'suspended' ? 'Reactivate' : 'Suspend'}</button>}{' '}
              {superAdmin && ['user', 'admin'].includes(user.role.toLowerCase().replaceAll(' ', '')) && user.status === 'active' &&
                <button onClick={() => changeRole(user.uid, user.role.toLowerCase() === 'admin' ? 'user' : 'admin')}>
                  {user.role.toLowerCase() === 'admin' ? 'Remove admin' : 'Make admin'}
                </button>}</td></tr>)}
        </tbody></table></div> : !loading && <div className="admin-state">No matching accounts.</div>}
        {cursor && <button className="admin-next" onClick={() => loadUsers(cursor)}>Next page</button>}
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
      {!loading && !['Overview', 'System Health', 'Users', 'Account Management', 'Administrators', 'Roles and Permissions', 'Announcements', 'Feedback'].includes(section) &&
        <div className="admin-state">This module is not connected to a backend data source yet.</div>}
    </section>
  </main>;
}

function Metric({ label, value }) {
  return <article className="admin-card"><span>{label}</span><strong>{value ?? 'Unavailable'}</strong></article>;
}
