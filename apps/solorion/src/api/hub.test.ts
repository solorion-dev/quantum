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

  it('normalizes storage, backups, and alerts (array shapes)', () => {
    expect(normalizeStorage([{ mount: '/srv/ai', usePct: 73, availGB: 13 }])[0].mount).toBe('/srv/ai');
    expect(normalizeBackups([{ name: 'tritium-backup', status: 'success' }])[0].ok).toBe(true);
    expect(normalizeAlerts([{ service: 'codex-mirror', level: 'warning', message: 'gitleaks blocked' }])[0].service).toBe('codex-mirror');
  });

  it('normalizes real Tritium /api/backups object and /api/alerts {at,text,kind} shapes', () => {
    const backups = normalizeBackups({
      last: {
        name: 'backup-2026-12-28',
        at: '2026-12-28T03:00:00.000Z',
        ageSec: 70000,
        sizeKB: 43008,
      },
      lastExitOk: true,
      backupCount: 14,
      stateCount: 14,
      retainDays: 14,
    });
    expect(backups).toHaveLength(1);
    expect(backups[0].name).toBe('backup-2026-12-28');
    expect(backups[0].ok).toBe(true);
    expect(backups[0].status).toBe('ok');
    expect(backups[0].lastRun).toBe('2026-12-28T03:00:00.000Z');
    expect(backups[0].detail).toBe('42.0 MB · 14 snapshots (14d retain)');

    const failedBackup = normalizeBackups({ last: null, lastExitOk: false, backupCount: 0, retainDays: 14 });
    expect(failedBackup[0].name).toBe('tritium-backup');
    expect(failedBackup[0].ok).toBe(false);
    expect(failedBackup[0].status).toBe('failed');

    const alerts = normalizeAlerts([
      { at: '2026-12-28T10:00:00-05:00', text: 'nebula-archive is DOWN', kind: 'down' },
      { at: '2026-12-28T10:05:00-05:00', text: 'nebula-archive recovered', kind: 'up' },
      { at: '2026-12-28T10:10:00-05:00', text: 'check completed', kind: 'info' },
    ]);
    expect(alerts).toHaveLength(3);
    expect(alerts[0]).toMatchObject({ level: 'error', message: 'nebula-archive is DOWN', ts: '2026-12-28T10:00:00-05:00' });
    expect(alerts[1]).toMatchObject({ level: 'ok', message: 'nebula-archive recovered' });
    expect(alerts[2]).toMatchObject({ level: 'info', message: 'check completed' });
  });
});
