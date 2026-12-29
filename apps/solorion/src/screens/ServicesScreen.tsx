import { useMemo, useState } from 'react';
import { ExternalLink, FileText, X } from 'lucide-react';
import { fetchServiceLogs, SOLORION_CORE_LINKS, type HubService } from '../api/hub';
import type { NetworkMode } from '../api/config';

interface Props {
  hubUrl: string;
  mcpKey?: string;
  networkMode: NetworkMode;
  services: HubService[];
}

export function ServicesScreen({ hubUrl, mcpKey, networkMode, services }: Props) {
  const [query, setQuery] = useState('');
  const [cat, setCat] = useState('All');
  const [logModal, setLogModal] = useState<{ name: string; id: string; text: string; loading: boolean; error: string | null } | null>(null);

  const cats = useMemo(() => {
    const set = new Set<string>(['All']);
    for (const s of services) set.add(s.cat || 'Other');
    return Array.from(set);
  }, [services]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return services.filter((s) => {
      if (cat !== 'All' && s.cat !== cat) return false;
      if (!q) return true;
      return (
        s.name.toLowerCase().includes(q) ||
        s.id.toLowerCase().includes(q) ||
        (s.desc || '').toLowerCase().includes(q)
      );
    });
  }, [services, cat, query]);

  async function openLogs(s: HubService) {
    setLogModal({ name: s.name, id: s.id, text: '', loading: true, error: null });
    try {
      const text = await fetchServiceLogs(hubUrl, s.id, 40, mcpKey);
      setLogModal({ name: s.name, id: s.id, text: text || '(empty)', loading: false, error: null });
    } catch (err) {
      setLogModal({
        name: s.name,
        id: s.id,
        text: '',
        loading: false,
        error: err instanceof Error ? err.message : 'Unable to fetch logs.',
      });
    }
  }

  return (
    <div>
      <div className="page-head">
        <div>
          <h1>Services &amp; Apps</h1>
          <p className="page-sub">
            Tailscale-first links with LAN fallbacks. Active preference: <strong className="mono">{networkMode}</strong>
          </p>
        </div>
      </div>

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-title">
          <span>Solorion Quick Launch</span>
          <span className="mono">{SOLORION_CORE_LINKS.length}</span>
        </div>
        <div className="grid-3">
          {SOLORION_CORE_LINKS.map((l) => {
            const primary = networkMode === 'lan' && l.lanUrl ? l.lanUrl : l.url;
            return (
              <a
                key={l.id}
                href={primary}
                target="_blank"
                rel="noreferrer"
                className="card"
                style={{
                  padding: '12px 14px',
                  background: 'var(--panel-2)',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 4,
                  color: 'inherit',
                  textDecoration: 'none',
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                  <strong style={{ fontSize: 13 }}>{l.name}</strong>
                  <ExternalLink size={12} color="var(--muted)" />
                </div>
                <span style={{ fontSize: 11, color: 'var(--muted)' }}>{l.desc}</span>
              </a>
            );
          })}
        </div>
      </div>

      <div className="search-bar">
        <input
          className="input"
          placeholder="Search services (hub, nebula, ollama, mail, tracker…)"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          aria-label="Search services"
        />
      </div>

      <div className="pills">
        {cats.map((c) => (
          <button key={c} type="button" className={`pill ${cat === c ? 'active' : ''}`} onClick={() => setCat(c)}>
            {c}
          </button>
        ))}
      </div>

      {filtered.length === 0 ? (
        <div className="card empty-state">No live Hub services matched. Use Quick Launch above or sign in on Dashboard.</div>
      ) : (
        <div className="grid-3">
          {filtered.map((s) => {
            const primary = networkMode === 'lan' && s.lanUrl ? s.lanUrl : s.url || s.lanUrl;
            const secondary = networkMode === 'lan' ? s.url : s.lanUrl;
            return (
              <div className="card svc-card" key={s.id}>
                <div className="svc-head">
                  <div>
                    <h3 className="svc-name">{s.name}</h3>
                    <span className="mono" style={{ fontSize: 11, color: 'var(--muted)' }}>
                      {s.cat}
                      {s.port ? ` · :${s.port}` : ''}
                    </span>
                  </div>
                  <span className={`badge ${s.status === 'up' ? 'ok' : s.status === 'down' ? 'err' : s.status === 'degraded' ? 'warn' : ''}`}>
                    <span className={`dot ${s.status === 'up' ? 'ok' : s.status === 'down' ? 'err' : s.status === 'degraded' ? 'warn' : ''}`} />
                    {s.status}
                    {s.latencyMs != null ? ` ${s.latencyMs}ms` : ''}
                  </span>
                </div>
                {s.desc && <p className="svc-desc">{s.desc}</p>}
                <div className="svc-foot">
                  {primary && (
                    <a className="btn sm primary" href={primary} target="_blank" rel="noreferrer">
                      <ExternalLink size={12} /> Open
                    </a>
                  )}
                  {secondary && secondary !== primary && (
                    <a className="btn sm" href={secondary} target="_blank" rel="noreferrer">
                      {networkMode === 'lan' ? 'Tailnet' : 'LAN'}
                    </a>
                  )}
                  {s.unit && (
                    <button type="button" className="btn sm" onClick={() => openLogs(s)}>
                      <FileText size={12} /> Logs
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {logModal && (
        <div className="modal-backdrop" onClick={() => setLogModal(null)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <div className="card-title" style={{ marginBottom: 12 }}>
              <span>Logs — {logModal.name}</span>
              <button type="button" className="btn sm" onClick={() => setLogModal(null)}>
                <X size={13} /> Close
              </button>
            </div>
            {logModal.loading && <div className="empty-state">Loading recent logs from Hub API…</div>}
            {logModal.error && <p style={{ color: 'var(--err)', fontSize: 13 }}>{logModal.error}</p>}
            {!logModal.loading && !logModal.error && <pre className="log-pre">{logModal.text}</pre>}
          </div>
        </div>
      )}
    </div>
  );
}
