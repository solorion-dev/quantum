import { describe, expect, it } from 'vitest';
import { normalizeAlerts, normalizeBackups, normalizeServices, normalizeStorage, normalizeVitals } from './hub';

describe('hub normalizers', () => {
  it('normalizes vitals and GPU metrics safely without inventing values', () => {
    const v = normalizeVitals({
      cpuPct: 24.5,
      nproc: 24,
      load1: 1.5,
      memPct: 52,
      memUsedGB: 39,
      memTotalGB: 75,
      swapPct: 99,
      uptimeSec: 1944000,
      gpus: [{ name: 'RTX 2060 SUPER', memUsedMB: 7050, memTotalMB: 8192, tempC: 39, powerW: 9 }],
    });
    expect(v?.cpuPct).toBe(24.5);
    expect(v?.swapPct).toBe(99);
    expect(v?.gpus[0]?.name).toBe('RTX 2060 SUPER');
    expect(normalizeVitals(null)).toBeNull();
  });

  it('merges services catalog with live probe statuses', () => {
    const svcs = normalizeServices(
      [{ id: 'hub', name: 'Hub', cat: 'Core', url: 'https://hub.solorion.dev', port: 8091 }],
      [{ id: 'hub', status: 'up', latencyMs: 12, code: 200 }],
    );
    expect(svcs).toHaveLength(1);
    expect(svcs[0].status).toBe('up');
    expect(svcs[0].lanUrl).toBe('http://192.168.4.196:8091');
  });

  it('normalizes storage, backups, and alerts', () => {
    expect(normalizeStorage([{ mount: '/srv/ai', usePct: 73, availGB: 13 }])[0].mount).toBe('/srv/ai');
    expect(normalizeBackups([{ name: 'tritium-backup', status: 'success' }])[0].ok).toBe(true);
    expect(normalizeAlerts([{ service: 'codex-mirror', level: 'warning', message: 'gitleaks blocked' }])[0].service).toBe('codex-mirror');
  });
});
