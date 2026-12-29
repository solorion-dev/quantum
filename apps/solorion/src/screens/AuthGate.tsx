import { useState, type FormEvent } from 'react';
import { Lock, RefreshCw } from 'lucide-react';
import { loginHub } from '../api/hub';

interface AuthGateProps {
  hubUrl: string;
  onAuthenticated: () => void;
  onRetry: () => void;
}

export function AuthGate({ hubUrl, onAuthenticated, onRetry }: AuthGateProps) {
  const [passphrase, setPassphrase] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (!passphrase.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await loginHub(hubUrl, passphrase);
      setPassphrase('');
      onAuthenticated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sign-in failed.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="card" style={{ marginBottom: 16, borderColor: 'var(--violet)' }}>
      <div className="card-title">
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          <Lock size={14} /> Solorion Hub Sign-In
        </span>
        <button type="button" className="btn sm" onClick={onRetry}>
          <RefreshCw size={12} /> Retry tailnet auth
        </button>
      </div>
      <p style={{ margin: '0 0 12px', fontSize: 13, color: 'var(--muted)' }}>
        Connect using your existing Solorion Hub session (<span className="mono">{hubUrl}</span>). On Tailscale your
        identity is checked automatically; otherwise enter your existing Hub passphrase.
      </p>
      <form onSubmit={onSubmit} style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
        <input
          type="password"
          className="input"
          style={{ flex: 1, minWidth: 200 }}
          placeholder="Existing Hub passphrase"
          value={passphrase}
          onChange={(e) => setPassphrase(e.target.value)}
          aria-label="Hub passphrase"
        />
        <button type="submit" className="btn primary" disabled={busy}>
          {busy ? 'Signing in…' : 'Sign in'}
        </button>
      </form>
      {error && <p style={{ margin: '8px 0 0', fontSize: 12, color: 'var(--err)' }}>{error}</p>}
    </div>
  );
}
