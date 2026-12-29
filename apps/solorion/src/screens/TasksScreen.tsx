import { useCallback, useEffect, useState } from 'react';
import { RefreshCw, Save, ExternalLink } from 'lucide-react';
import {
  fetchTrackerItem,
  fetchTrackerItems,
  TRACKER_STATUSES,
  updateTrackerItem,
  type TrackerItem,
} from '../api/tracker';

interface Props {
  trackerUrl: string;
}

const PRIO_BADGE: Record<string, string> = {
  critical: 'err',
  high: 'warn',
  medium: 'cyan',
  low: '',
  none: '',
};

export function TasksScreen({ trackerUrl }: Props) {
  const [statusFilter, setStatusFilter] = useState<string>('in_progress');
  const [query, setQuery] = useState('');
  const [items, setItems] = useState<TrackerItem[]>([]);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [total, setTotal] = useState(0);
  const [selected, setSelected] = useState<TrackerItem | null>(null);
  const [editStatus, setEditStatus] = useState('');
  const [editPriority, setEditPriority] = useState('');
  const [editTitle, setEditTitle] = useState('');
  const [editBody, setEditBody] = useState('');
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetchTrackerItems(trackerUrl, { status: statusFilter, q: query, limit: 80 });
      setItems(res.items);
      setCounts(res.counts);
      setTotal(res.total);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Tracker unreachable.');
    } finally {
      setLoading(false);
    }
  }, [trackerUrl, statusFilter, query]);

  useEffect(() => {
    void load();
  }, [load]);

  async function selectItem(it: TrackerItem) {
    setNotice(null);
    setError(null);
    setSelected(it);
    setEditStatus(it.status);
    setEditPriority(it.priority);
    setEditTitle(it.title);
    setEditBody(it.body || '');
    try {
      const full = await fetchTrackerItem(trackerUrl, it.id);
      setSelected(full);
      setEditStatus(full.status);
      setEditPriority(full.priority);
      setEditTitle(full.title);
      setEditBody(full.body || '');
    } catch {
      // Keep summary data visible if detail request fails.
    }
  }

  async function saveChanges() {
    if (!selected) return;
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await updateTrackerItem(trackerUrl, selected.id, {
        title: editTitle,
        status: editStatus,
        priority: editPriority,
        body: editBody,
      });
      setSelected(updated);
      setNotice(`Saved ${updated.id}`);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Save failed.');
    } finally {
      setSaving(false);
    }
  }

  return (
    <div>
      <div className="page-head">
        <div>
          <h1>Tracker Tasks</h1>
          <p className="page-sub">
            {total} items in system of record (<span className="mono">{trackerUrl}</span>)
          </p>
        </div>
        <div className="actions-row">
          <a className="btn" href={trackerUrl} target="_blank" rel="noreferrer">
            <ExternalLink size={13} /> Open Board
          </a>
          <button type="button" className="btn" onClick={load} disabled={loading}>
            <RefreshCw size={13} /> {loading ? 'Loading…' : 'Refresh'}
          </button>
        </div>
      </div>

      <div className="search-bar">
        <input
          className="input"
          placeholder="Search TRK ID or title…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          aria-label="Search tasks"
        />
      </div>

      <div className="pills">
        <button
          type="button"
          className={`pill ${statusFilter === 'all' ? 'active' : ''}`}
          onClick={() => setStatusFilter('all')}
        >
          All <span className="mono">{total}</span>
        </button>
        {TRACKER_STATUSES.map((st) => (
          <button
            key={st}
            type="button"
            className={`pill ${statusFilter === st ? 'active' : ''}`}
            onClick={() => setStatusFilter(st)}
          >
            {st.replace('_', ' ')} <span className="mono">{counts[st] ?? 0}</span>
          </button>
        ))}
      </div>

      {error && (
        <div className="banner warning" role="alert">
          <p className="banner-msg">{error}</p>
        </div>
      )}

      <div className="split-pane">
        <div>
          {items.length === 0 && !loading ? (
            <div className="card empty-state">No tasks in this filter.</div>
          ) : (
            items.map((it) => (
              <button
                key={it.id}
                type="button"
                className={`task-item ${selected?.id === it.id ? 'active' : ''}`}
                onClick={() => selectItem(it)}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6, marginBottom: 4 }}>
                  <span className="mono" style={{ fontSize: 11, color: 'var(--violet-soft)', fontWeight: 600 }}>
                    {it.id}
                  </span>
                  <div style={{ display: 'flex', gap: 4 }}>
                    {it.stale && <span className="badge warn">stale</span>}
                    <span className={`badge ${PRIO_BADGE[it.priority] || ''}`}>{it.priority}</span>
                  </div>
                </div>
                <div style={{ fontSize: 13, fontWeight: 500, lineHeight: 1.4 }}>{it.title}</div>
                <div style={{ fontSize: 11, color: 'var(--muted)', marginTop: 4 }}>
                  {it.status.replace('_', ' ')}
                  {it.assignee ? ` · ${it.assignee}` : ''}
                </div>
              </button>
            ))
          )}
        </div>

        <div className="card">
          {!selected ? (
            <div className="empty-state">Select a task to view details and update status, priority, or notes.</div>
          ) : (
            <div>
              <div className="card-title">
                <span className="mono">{selected.id}</span>
                <span className="badge">{selected.kind}</span>
              </div>
              <div className="field">
                <label htmlFor="task-title">Title</label>
                <input
                  id="task-title"
                  className="input"
                  value={editTitle}
                  onChange={(e) => setEditTitle(e.target.value)}
                />
              </div>
              <div className="grid-2" style={{ marginBottom: 0 }}>
                <div className="field">
                  <label htmlFor="task-status">Status</label>
                  <select
                    id="task-status"
                    className="select"
                    value={editStatus}
                    onChange={(e) => setEditStatus(e.target.value)}
                  >
                    {TRACKER_STATUSES.map((st) => (
                      <option key={st} value={st}>
                        {st.replace('_', ' ')}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="task-prio">Priority</label>
                  <select
                    id="task-prio"
                    className="select"
                    value={editPriority}
                    onChange={(e) => setEditPriority(e.target.value)}
                  >
                    {['critical', 'high', 'medium', 'low', 'none'].map((p) => (
                      <option key={p} value={p}>
                        {p}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
              <div className="field">
                <label htmlFor="task-body">Details</label>
                <textarea
                  id="task-body"
                  className="textarea"
                  value={editBody}
                  onChange={(e) => setEditBody(e.target.value)}
                />
              </div>
              <div className="actions-row">
                <button type="button" className="btn primary" onClick={saveChanges} disabled={saving}>
                  <Save size={13} /> {saving ? 'Saving…' : 'Save to Tracker'}
                </button>
                {notice && <span className="badge ok">{notice}</span>}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
