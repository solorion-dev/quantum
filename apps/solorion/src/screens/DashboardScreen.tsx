import { RefreshCw, AlertTriangle, CheckCircle2, HardDrive, Cpu, ShieldCheck } from 'lucide-react';
import type { DashboardSnapshot } from '../api/hub';
import { AuthGate } from './AuthGate';

interface Props {
  hubUrl: string;
  data: DashboardSnapshot | null;
  loading: boolean;
  onRefresh: () => void;
}

function fmtUptime(sec: number | null): string {
  if (sec == null) return '—';
  const days = Math.floor(sec / 86400);
  const hrs = Math.floor((sec % 86400) / 3600);
  const mins = Math.floor((sec % 3600) / 60);
  if (days > 0) return `${days}d ${hrs}h`;
  return `${hrs}h ${mins}m`;
}

function barTone(pct: number | null | undefined): string {
  if (pct == null) return '';
  if (pct >= 90) return 'err';
  if (pct >= 75) return 'warn';
  return 'ok';
}

export function DashboardScreen({ hubUrl, data, loading, onRefresh }: Props) {
  const v = data?.vitals;
  const ann = data?.announcement;
  const upCount = data?.services.filter((s) => s.status === 'up').length ?? 0;
  const totalSvc = data?.services.length ?? 0;

  return (
    <div>
      <div className="page-head">
        <div>
          <h1>Tritium Dashboard</h1>
          <p className="page-sub">
            Live host telemetry from <span className="mono">{hubUrl}</span>
          </p>
        </div>
        <div className="actions-row">
          <span className={`badge ${data?.online ? 'ok' : data?.authRequired ? 'warn' : 'err'}`}>
            <span className={`dot ${data?.online ? 'ok' : data?.authRequired ? 'warn' : 'err'}`} />
            {data?.online ? 'Tritium Online' : data?.authRequired ? 'Auth Required' : 'Offline'}
          </span>
          <button type="button" className="btn" onClick={onRefresh} disabled={loading}>
            <RefreshCw size={14} /> {loading ? 'Refreshing…' : 'Refresh'}
          </button>
        </div>
      </div>

      {data?.authRequired && <AuthGate hubUrl={hubUrl} onAuthenticated={onRefresh} onRetry={onRefresh} />}

      {!data?.authRequired && data?.error && (
        <div className="banner warning" role="alert">
          <div>
            <p className="banner-title">Hub API unreachable</p>
            <p className="banner-msg">{data.error}. Verify Tailscale/LAN connectivity in Settings.</p>
          </div>
        </div>
      )}

      {ann?.enabled && ann.message && (
        <div className={`banner ${ann.level}`} role="status">
          <div>
            <p className="banner-title">{ann.title || 'Solorion Notice'}</p>
            <p className="banner-msg">{ann.message}</p>
          </div>
          {ann.updatedAt && (
            <span className="mono" style={{ fontSize: 10, color: 'var(--muted)', whiteSpace: 'nowrap' }}>
              {ann.updatedAt.slice(0, 10)}
            </span>
          )}
        </div>
      )}

      <div className="kpi-grid">
        <div className="kpi">
          <div className="kpi-label">CPU</div>
          <div className="kpi-val">{v?.cpuPct != null ? `${Math.round(v.cpuPct)}%` : '—'}</div>
          <div className="kpi-meta">{v?.nproc ? `${v.nproc} threads` : 'Load ' + (v?.load1 != null ? v.load1.toFixed(2) : '—')}</div>
        </div>
        <div className="kpi">
          <div className="kpi-label">Memory</div>
          <div className="kpi-val">{v?.memPct != null ? `${Math.round(v.memPct)}%` : '—'}</div>
          <div className="kpi-meta">
            {v?.memUsedGB != null && v?.memTotalGB != null ? `${v.memUsedGB.toFixed(1)} / ${v.memTotalGB.toFixed(0)} GiB` : '—'}
          </div>
        </div>
        <div className="kpi">
          <div className="kpi-label">Swap</div>
          <div className="kpi-val" style={{ color: (v?.swapPct ?? 0) >= 90 ? 'var(--err)' : undefined }}>
            {v?.swapPct != null ? `${Math.round(v.swapPct)}%` : '—'}
          </div>
          <div className="kpi-meta">{(v?.swapPct ?? 0) >= 90 ? 'High swap pressure' : 'Normal'}</div>
        </div>
        <div className="kpi">
          <div className="kpi-label">Uptime</div>
          <div className="kpi-val">{fmtUptime(v?.uptimeSec ?? null)}</div>
          <div className="kpi-meta">
            {totalSvc > 0 ? `${upCount}/${totalSvc} services up` : 'Load ' + (v?.load5 != null ? v.load5.toFixed(2) : '—')}
          </div>
        </div>
      </div>

      <div className="grid-2">
        <div className="card">
          <div className="card-title">
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              <Cpu size={14} /> GPUs &amp; VRAM
            </span>
            <span className="mono">{v?.gpus.length ?? 0}</span>
          </div>
          {v && v.gpus.length > 0 ? (
            v.gpus.map((g, i) => {
              const vramPct =
                g.memUsedMB != null && g.memTotalMB ? Math.round((g.memUsedMB / g.memTotalMB) * 100) : null;
              return (
                <div className="bar-row" key={i}>
                  <div className="bar-top">
                    <span>{g.name || `GPU ${i}`}</span>
                    <span className="mono" style={{ color: 'var(--muted)' }}>
                      {g.memUsedMB != null && g.memTotalMB != null
                        ? `${Math.round(g.memUsedMB)}/${Math.round(g.memTotalMB)} MiB`
                        : 'Shared UMA'}
                      {g.tempC != null ? ` · ${g.tempC}°C` : ''}
                      {g.powerW != null ? ` · ${g.powerW}W` : ''}
                    </span>
                  </div>
                  <div className="bar-track">
                    <div className={`bar-fill ${vramPct != null ? barTone(vramPct) : 'violet'}`} style={{ width: `${vramPct ?? g.utilPct ?? 12}%` }} />
                  </div>
                </div>
              );
            })
          ) : (
            <div className="empty-state">No GPU telemetry reported yet.</div>
          )}
        </div>

        <div className="card">
          <div className="card-title">
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              <HardDrive size={14} /> Storage Mounts
            </span>
            <span className="mono">{data?.storage.length ?? 0}</span>
          </div>
          {data && data.storage.length > 0 ? (
            data.storage.slice(0, 6).map((m) => (
              <div className="bar-row" key={m.mount}>
                <div className="bar-top">
                  <span className="mono">{m.mount}</span>
                  <span className="mono" style={{ color: 'var(--muted)' }}>
                    {m.usePct != null ? `${Math.round(m.usePct)}%` : '—'}
                    {m.availGB != null ? ` · ${m.availGB.toFixed(1)}G free` : ''}
                  </span>
                </div>
                <div className="bar-track">
                  <div className={`bar-fill ${barTone(m.usePct)}`} style={{ width: `${Math.min(100, m.usePct ?? 0)}%` }} />
                </div>
              </div>
            ))
          ) : (
            <div className="empty-state">No storage metrics reported yet.</div>
          )}
        </div>
      </div>

      <div className="grid-2">
        <div className="card">
          <div className="card-title">
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              <ShieldCheck size={14} /> Backups
            </span>
            <span className="mono">{data?.backups.length ?? 0}</span>
          </div>
          {data && data.backups.length > 0 ? (
            data.backups.slice(0, 8).map((b) => (
              <div className="list-row" key={b.name}>
                <div style={{ minWidth: 0 }}>
                  <div>{b.name}</div>
                  {b.detail && <div style={{ fontSize: 12, color: 'var(--muted)' }}>{b.detail}</div>}
                </div>
                <span className={`badge ${b.ok ? 'ok' : 'warn'}`}>
                  {b.ok ? <CheckCircle2 size={11} /> : <AlertTriangle size={11} />}
                  {b.status || (b.ok ? 'OK' : 'Check')}
                </span>
              </div>
            ))
          ) : (
            <div className="empty-state">No backup status returned by Hub API.</div>
          )}
        </div>

        <div className="card">
          <div className="card-title">
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              <AlertTriangle size={14} /> Active Alerts
            </span>
            <span className="mono">{data?.alerts.length ?? 0}</span>
          </div>
          {data && data.alerts.length > 0 ? (
            data.alerts.slice(0, 8).map((a, i) => (
              <div className="list-row" key={a.id || i}>
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontWeight: 500 }}>{a.service || a.level || 'Alert'}</div>
                  <div style={{ fontSize: 12, color: 'var(--muted)' }}>{a.message}</div>
                </div>
                <span className={`badge ${a.level === 'critical' || a.level === 'error' ? 'err' : a.level === 'ok' ? 'ok' : 'warn'}`}>
                  {a.level || 'warn'}
                </span>
              </div>
            ))
          ) : (
            <div className="empty-state">No active alerts reported.</div>
          )}
        </div>
      </div>
    </div>
  );
}
