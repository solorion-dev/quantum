import { useCallback, useEffect, useState } from 'react';
import { ExternalLink, Mail as MailIcon, RefreshCw } from 'lucide-react';
import { listMail, MAIL_FOLDERS, readMail, type MailDetail, type MailFolder, type MailSummary } from '../api/mail';

interface Props {
  hubUrl: string;
  mcpKey: string;
  webmailUrl: string;
  onOpenSettings: () => void;
}

export function MailScreen({ hubUrl, mcpKey, webmailUrl, onOpenSettings }: Props) {
  const [folder, setFolder] = useState<MailFolder>('INBOX');
  const [mailbox, setMailbox] = useState<string | null>(null);
  const [messages, setMessages] = useState<MailSummary[]>([]);
  const [selected, setSelected] = useState<MailDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [reading, setReading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!mcpKey.trim()) {
      setMessages([]);
      setSelected(null);
      setError(null);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const res = await listMail(hubUrl, mcpKey, folder, 25);
      setMailbox(res.mailbox || null);
      setMessages(res.messages);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load mail.');
    } finally {
      setLoading(false);
    }
  }, [hubUrl, mcpKey, folder]);

  useEffect(() => {
    void load();
  }, [load]);

  async function openMsg(m: MailSummary) {
    setReading(true);
    setError(null);
    try {
      const detail = await readMail(hubUrl, mcpKey, m.uid, folder);
      setSelected(detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to read message.');
    } finally {
      setReading(false);
    }
  }

  return (
    <div>
      <div className="page-head">
        <div>
          <h1>Internal Mail</h1>
          <p className="page-sub">
            {mailbox ? `${mailbox} · ` : ''}Read-only MVP via <span className="mono">quantum_mail_*</span> MCP tools
          </p>
        </div>
        <div className="actions-row">
          <span className="badge violet">Read-only MVP</span>
          <a className="btn primary" href={webmailUrl} target="_blank" rel="noreferrer">
            <ExternalLink size={13} /> Open Webmail
          </a>
        </div>
      </div>

      {!mcpKey.trim() ? (
        <div className="card empty-state" style={{ padding: 36 }}>
          <MailIcon size={28} color="var(--muted)" />
          <h3 style={{ margin: '12px 0 6px', fontSize: 16 }}>Connect your Solorion / DSECT mailbox</h3>
          <p style={{ margin: '0 auto 16px', maxWidth: 460, color: 'var(--muted)' }}>
            Internal mail reads through your existing Hub MCP worker key (no IMAP password stored in the app). Add your
            key in Settings, or open Roundcube directly to read and send mail.
          </p>
          <div className="actions-row" style={{ justifyContent: 'center' }}>
            <button type="button" className="btn primary" onClick={onOpenSettings}>
              Open Settings
            </button>
            <a className="btn" href={webmailUrl} target="_blank" rel="noreferrer">
              <ExternalLink size={13} /> Roundcube ({webmailUrl})
            </a>
          </div>
        </div>
      ) : (
        <>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 12 }}>
            <div className="pills" style={{ marginBottom: 0 }}>
              {MAIL_FOLDERS.map((f) => (
                <button
                  key={f}
                  type="button"
                  className={`pill ${folder === f ? 'active' : ''}`}
                  onClick={() => {
                    setFolder(f);
                    setSelected(null);
                  }}
                >
                  {f}
                </button>
              ))}
            </div>
            <button type="button" className="btn sm" onClick={load} disabled={loading}>
              <RefreshCw size={12} /> {loading ? 'Loading…' : 'Refresh'}
            </button>
          </div>

          {error && (
            <div className="banner warning" role="alert">
              <p className="banner-msg">{error}</p>
            </div>
          )}

          <div className="split-pane">
            <div>
              {messages.length === 0 && !loading ? (
                <div className="card empty-state">No messages in {folder}.</div>
              ) : (
                messages.map((m) => (
                  <button
                    key={m.uid}
                    type="button"
                    className={`mail-item ${selected?.uid === m.uid ? 'active' : ''}`}
                    onClick={() => openMsg(m)}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, marginBottom: 4 }}>
                      <strong style={{ fontSize: 13 }}>{m.subject}</strong>
                      {m.unread && <span className="dot cyan" title="Unread" />}
                    </div>
                    <div style={{ fontSize: 12, color: 'var(--muted)' }}>{m.from}</div>
                    <div className="mono" style={{ fontSize: 10, color: 'var(--muted)', marginTop: 4 }}>
                      {m.date}
                    </div>
                    {m.triage && (
                      <div style={{ fontSize: 11, color: 'var(--violet-soft)', marginTop: 4 }}>{m.triage}</div>
                    )}
                  </button>
                ))
              )}
            </div>

            <div className="card">
              {reading ? (
                <div className="empty-state">Loading message…</div>
              ) : selected ? (
                <div>
                  <h2 style={{ margin: '0 0 8px', fontSize: 18 }}>{selected.subject}</h2>
                  <div style={{ fontSize: 12, color: 'var(--muted)', marginBottom: 14, borderBottom: '1px solid var(--border)', paddingBottom: 10 }}>
                    <div><strong>From:</strong> {selected.from}</div>
                    {selected.to && <div><strong>To:</strong> {selected.to}</div>}
                    <div className="mono" style={{ marginTop: 2 }}>{selected.date}</div>
                  </div>
                  <pre className="log-pre" style={{ maxHeight: 460, fontFamily: 'var(--font-sans)', fontSize: 13 }}>
                    {selected.body || '(empty body)'}
                  </pre>
                  {selected.attachments && selected.attachments.length > 0 && (
                    <div style={{ marginTop: 12, fontSize: 12, color: 'var(--muted)' }}>
                      Attachments: {selected.attachments.map((a) => a.name).join(', ')}
                    </div>
                  )}
                </div>
              ) : (
                <div className="empty-state">Select a message to read. Compose/send is handled in Roundcube.</div>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
