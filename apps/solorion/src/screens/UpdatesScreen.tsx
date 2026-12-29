import { useEffect, useState } from 'react';
import { Save, Megaphone } from 'lucide-react';
import { saveAnnouncement, type Announcement, type AnnouncementLevel } from '../api/hub';

interface Props {
  hubUrl: string;
  mcpKey?: string;
  current: Announcement | null;
  onSaved: (next: Announcement) => void;
}

export function UpdatesScreen({ hubUrl, mcpKey, current, onSaved }: Props) {
  const [title, setTitle] = useState(current?.title || '');
  const [message, setMessage] = useState(current?.message || '');
  const [level, setLevel] = useState<AnnouncementLevel>(current?.level || 'info');
  const [enabled, setEnabled] = useState<boolean>(Boolean(current?.enabled));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [okMsg, setOkMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!current) return;
    setTitle(current.title);
    setMessage(current.message);
    setLevel(current.level);
    setEnabled(current.enabled);
  }, [current]);

  async function onSave() {
    setSaving(true);
    setError(null);
    setOkMsg(null);
    try {
      const next = await saveAnnouncement(hubUrl, { title, message, level, enabled }, mcpKey);
      onSaved(next);
      setOkMsg('Announcement saved live to Hub API.');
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
          <h1>Updates &amp; Info Messages</h1>
          <p className="page-sub">
            Edit the notice banner shown on Solorion Hub and the App Dashboard (<span className="mono">PUT /api/announcement</span>)
          </p>
        </div>
      </div>

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-title">
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            <Megaphone size={14} /> Live Preview
          </span>
          <span className={`badge ${enabled && message.trim() ? 'ok' : ''}`}>
            {enabled && message.trim() ? 'Visible' : 'Hidden'}
          </span>
        </div>
        <div className={`banner ${level}`} style={{ marginBottom: 0, opacity: enabled ? 1 : 0.55 }}>
          <div>
            <p className="banner-title">{title || 'Solorion Notice'}</p>
            <p className="banner-msg">{message || 'Enter an update message below to preview how it will appear to users.'}</p>
          </div>
          <span className="badge">{level}</span>
        </div>
      </div>

      <div className="card">
        <div className="field">
          <label style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer' }}>
            <input
              type="checkbox"
              checked={enabled}
              onChange={(e) => setEnabled(e.target.checked)}
              aria-label="Enable announcement banner"
            />
            Show announcement banner to users
          </label>
        </div>
        <div className="grid-2" style={{ marginBottom: 0 }}>
          <div className="field">
            <label htmlFor="ann-title">Title (max 120 chars)</label>
            <input
              id="ann-title"
              className="input"
              maxLength={120}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="e.g. Scheduled maintenance tonight"
            />
          </div>
          <div className="field">
            <label htmlFor="ann-level">Level</label>
            <select
              id="ann-level"
              className="select"
              value={level}
              onChange={(e) => setLevel(e.target.value as AnnouncementLevel)}
            >
              <option value="info">info</option>
              <option value="success">success</option>
              <option value="warning">warning</option>
              <option value="maintenance">maintenance</option>
            </select>
          </div>
        </div>
        <div className="field">
          <label htmlFor="ann-msg">Message (max 1000 chars)</label>
          <textarea
            id="ann-msg"
            className="textarea"
            maxLength={1000}
            value={message}
            onChange={(e) => setMessage(e.target.value)}
            placeholder="Write the update, status note, or info message…"
          />
          <span className="field-hint">{message.length} / 1000 characters</span>
        </div>

        <div className="actions-row">
          <button type="button" className="btn primary" onClick={onSave} disabled={saving}>
            <Save size={13} /> {saving ? 'Saving…' : 'Save Announcement'}
          </button>
          {okMsg && <span className="badge ok">{okMsg}</span>}
          {error && <span className="badge err">{error}</span>}
        </div>
        {current?.updatedAt && (
          <p className="field-hint" style={{ marginTop: 12 }}>
            Last updated {current.updatedAt} by {current.updatedBy || 'admin'}.
          </p>
        )}
      </div>
    </div>
  );
}
