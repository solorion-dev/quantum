import { useState } from 'react';
import { CheckCircle2, Moon, Sun, Wifi } from 'lucide-react';
import {
  activeHubUrl,
  activeTrackerUrl,
  APP_CHANNEL,
  APP_RELEASE,
  APP_VERSION,
  DEFAULT_SETTINGS,
  type SolorionSettings,
} from '../api/config';

interface Props {
  settings: SolorionSettings;
  onChange: (next: SolorionSettings) => void;
}

export function SettingsScreen({ settings, onChange }: Props) {
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<string | null>(null);

  function update<K extends keyof SolorionSettings>(key: K, value: SolorionSettings[K]) {
    onChange({ ...settings, [key]: value });
  }

  async function testConnections() {
    setTesting(true);
    setTestResult(null);
    const hub = activeHubUrl(settings);
    const trk = activeTrackerUrl(settings);
    const parts: string[] = [];
    try {
      const r = await fetch(`${hub}/api/health`);
      parts.push(`Hub: ${r.ok ? 'OK' : `HTTP ${r.status}`}`);
    } catch {
      parts.push('Hub: unreachable');
    }
    try {
      const r = await fetch(`${trk}/healthz`);
      parts.push(`Tracker: ${r.ok ? 'OK' : `HTTP ${r.status}`}`);
    } catch {
      parts.push('Tracker: unreachable');
    }
    setTestResult(parts.join(' · '));
    setTesting(false);
  }

  return (
    <div>
      <div className="page-head">
        <div>
          <h1>Settings</h1>
          <p className="page-sub">Server endpoints, network preference, theme, and release channel.</p>
        </div>
      </div>

      <div className="grid-2">
        <div className="card">
          <div className="card-title">
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              <Wifi size={14} /> Connectivity
            </span>
          </div>
          <div className="pills">
            <button
              type="button"
              className={`pill ${settings.networkMode === 'tailnet' ? 'active' : ''}`}
              onClick={() => update('networkMode', 'tailnet')}
            >
              Tailscale (Preferred)
            </button>
            <button
              type="button"
              className={`pill ${settings.networkMode === 'lan' ? 'active' : ''}`}
              onClick={() => update('networkMode', 'lan')}
            >
              LAN / Fallback
            </button>
          </div>
          <div className="field">
            <label htmlFor="s-hub-ts">Hub URL (Tailnet)</label>
            <input id="s-hub-ts" className="input mono" value={settings.hubTailnetUrl} onChange={(e) => update('hubTailnetUrl', e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="s-hub-lan">Hub URL (Fallback / ts.net)</label>
            <input id="s-hub-lan" className="input mono" value={settings.hubLanUrl} onChange={(e) => update('hubLanUrl', e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="s-trk-ts">Tracker URL (Tailnet)</label>
            <input id="s-trk-ts" className="input mono" value={settings.trackerTailnetUrl} onChange={(e) => update('trackerTailnetUrl', e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="s-trk-lan">Tracker URL (LAN)</label>
            <input id="s-trk-lan" className="input mono" value={settings.trackerLanUrl} onChange={(e) => update('trackerLanUrl', e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="s-mail">Webmail URL</label>
            <input id="s-mail" className="input mono" value={settings.webmailUrl} onChange={(e) => update('webmailUrl', e.target.value)} />
          </div>
          <div className="actions-row">
            <button type="button" className="btn primary" onClick={testConnections} disabled={testing}>
              <CheckCircle2 size={13} /> {testing ? 'Testing…' : 'Test Connections'}
            </button>
            <button type="button" className="btn" onClick={() => onChange({ ...DEFAULT_SETTINGS, theme: settings.theme })}>
              Reset Defaults
            </button>
            {testResult && <span className="badge cyan">{testResult}</span>}
          </div>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <div className="card">
            <div className="card-title">Appearance</div>
            <div className="pills" style={{ marginBottom: 0 }}>
              <button
                type="button"
                className={`pill ${settings.theme === 'dark' ? 'active' : ''}`}
                onClick={() => update('theme', 'dark')}
              >
                <Moon size={13} /> Obsidian Dark
              </button>
              <button
                type="button"
                className={`pill ${settings.theme === 'light' ? 'active' : ''}`}
                onClick={() => update('theme', 'light')}
              >
                <Sun size={13} /> Solorion Light
              </button>
            </div>
          </div>

          <div className="card">
            <div className="card-title">Mail Access (Optional MCP Worker Key)</div>
            <div className="field" style={{ marginBottom: 8 }}>
              <label htmlFor="s-mcp-key">Bearer Key (stored locally, never logged)</label>
              <input
                id="s-mcp-key"
                type="password"
                className="input mono"
                placeholder="Paste existing Hub MCP worker key…"
                value={settings.mcpKey}
                onChange={(e) => update('mcpKey', e.target.value)}
              />
            </div>
            <div className="actions-row">
              <button type="button" className="btn sm" onClick={() => update('mcpKey', '')} disabled={!settings.mcpKey}>
                Clear Key
              </button>
              <span className="field-hint">Used only for read-only <span className="mono">quantum_mail_*</span> requests.</span>
            </div>
          </div>

          <div className="card">
            <div className="card-title">About &amp; Channel</div>
            <div className="list-row">
              <span>Release</span>
              <span className="badge violet mono">{APP_RELEASE}</span>
            </div>
            <div className="list-row">
              <span>Version</span>
              <span className="mono">{APP_VERSION}</span>
            </div>
            <div className="list-row">
              <span>Channel</span>
              <span className="badge warn mono">{APP_CHANNEL}</span>
            </div>
            <div className="list-row">
              <span>Targets</span>
              <span style={{ fontSize: 12, color: 'var(--muted)' }}>Windows (Electron) · Android (Capacitor)</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
