export interface HubSession {
  ok: boolean;
  login?: string | null;
  name?: string | null;
  role?: string | null;
}

export interface HubGpu {
  name?: string | null;
  utilPct?: number | null;
  memUsedMB?: number | null;
  memTotalMB?: number | null;
  tempC?: number | null;
  powerW?: number | null;
}

export interface HubVitals {
  cpuPct: number | null;
  nproc: number | null;
  load1: number | null;
  load5: number | null;
  load15: number | null;
  memPct: number | null;
  memUsedGB: number | null;
  memTotalGB: number | null;
  swapPct: number | null;
  uptimeSec: number | null;
  gpus: HubGpu[];
}

export interface HubStorageMount {
  mount: string;
  sizeGB?: number | null;
  usedGB?: number | null;
  availGB?: number | null;
  usePct?: number | null;
}

export interface HubBackupEntry {
  name: string;
  ok?: boolean;
  status?: string;
  lastRun?: string | null;
  detail?: string | null;
}

export interface HubAlert {
  id?: string;
  service?: string;
  level?: string;
  message: string;
  ts?: string | null;
}

export type ServiceStatus = 'up' | 'down' | 'degraded' | 'unknown';

export interface HubService {
  id: string;
  name: string;
  cat: string;
  desc?: string;
  url?: string | null;
  lanUrl?: string | null;
  port?: number;
  unit?: string | null;
  status: ServiceStatus;
  latencyMs: number | null;
  code: number | null;
}

export type AnnouncementLevel = 'info' | 'success' | 'warning' | 'maintenance';

export interface Announcement {
  title: string;
  message: string;
  level: AnnouncementLevel;
  enabled: boolean;
  updatedAt: string | null;
  updatedBy: string | null;
}

export interface DashboardSnapshot {
  online: boolean;
  authRequired: boolean;
  error: string | null;
  vitals: HubVitals | null;
  storage: HubStorageMount[];
  backups: HubBackupEntry[];
  alerts: HubAlert[];
  services: HubService[];
  announcement: Announcement | null;
}

export const SOLORION_CORE_LINKS: { id: string; name: string; cat: string; desc: string; url: string; lanUrl?: string }[] = [
  { id: 'link-hub', name: 'Solorion Hub', cat: 'Core', desc: 'Operations dashboard, telemetry, and service index.', url: 'https://hub.solorion.dev', lanUrl: 'https://tritium-linux.fairy-chinstrap.ts.net' },
  { id: 'link-quantum', name: 'Quantum UI', cat: 'Core', desc: 'Official Solorion UI kit & server PWA.', url: 'https://quantum.solorion.dev' },
  { id: 'link-webui', name: 'OpenWebUI', cat: 'AI & LLM', desc: 'Local chat interface over Tritium models.', url: 'https://webui.solorion.dev' },
  { id: 'link-nebula', name: 'Nebula Studio', cat: 'Apps', desc: 'Multimodal image, video & audio generation studio.', url: 'https://nebula.solorion.dev' },
  { id: 'link-mail', name: 'Solorion Mail', cat: 'Core', desc: 'Roundcube webmail for Solorion & DSECT mailboxes.', url: 'https://mail.solorion.dev' },
  { id: 'link-chat', name: 'Element Chat', cat: 'Apps', desc: 'Matrix chat client for the house and fleet.', url: 'https://chat.solorion.dev' },
  { id: 'link-rp', name: 'Eidolon', cat: 'Apps', desc: 'Interactive studio and home roleplay surface.', url: 'https://rp.solorion.dev', lanUrl: 'https://tritium-linux.fairy-chinstrap.ts.net:8449' },
  { id: 'link-design', name: 'Design System', cat: 'Apps', desc: 'Solorion tokens, guidelines, and reference site.', url: 'https://design.solorion.dev' },
  { id: 'link-tracker', name: 'Tracker Board', cat: 'Core', desc: 'Self-hosted task & issue system of record.', url: 'https://tritium-linux.fairy-chinstrap.ts.net:8443', lanUrl: 'http://192.168.4.196:7654' },
  { id: 'link-ha', name: 'Home Assistant', cat: 'Media', desc: 'Home automation status, climate, and sensors.', url: 'https://tritium-linux.fairy-chinstrap.ts.net:8447', lanUrl: 'http://192.168.4.196:8123' },
  { id: 'link-authentik', name: 'Authentik SSO', cat: 'Core', desc: 'Identity provider console (tailnet only).', url: 'https://tritium-linux.fairy-chinstrap.ts.net:9443' },
  { id: 'link-hermes', name: 'Hermes WebUI', cat: 'AI & LLM', desc: 'Agent orchestration & gateway console.', url: 'https://tritium-linux.fairy-chinstrap.ts.net:8787' },
];

export class HubHttpError extends Error {
  readonly status: number;
  constructor(status: number, message: string) {
    super(message);
    this.name = 'HubHttpError';
    this.status = status;
  }
}

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);
  try {
    const res = await fetch(url, {
      credentials: 'include',
      ...init,
      signal: controller.signal,
    });
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try {
        const body = (await res.json()) as { error?: string; detail?: string };
        detail = body.detail || body.error || detail;
      } catch {
        // Keep HTTP status message.
      }
      throw new HubHttpError(res.status, detail);
    }
    return (await res.json()) as T;
  } finally {
    clearTimeout(timer);
  }
}

function num(v: unknown): number | null {
  return typeof v === 'number' && Number.isFinite(v) ? v : null;
}

export function normalizeVitals(raw: unknown): HubVitals | null {
  if (!raw || typeof raw !== 'object') return null;
  const r = raw as Record<string, unknown>;
  const loadArr = Array.isArray(r.load) ? r.load : [];
  const gpusRaw = Array.isArray(r.gpus) ? r.gpus : [];
  return {
    cpuPct: num(r.cpuPct ?? r.cpu),
    nproc: num(r.nproc ?? r.cpus),
    load1: num(r.load1 ?? loadArr[0]),
    load5: num(r.load5 ?? loadArr[1]),
    load15: num(r.load15 ?? loadArr[2]),
    memPct: num(r.memPct),
    memUsedGB: num(r.memUsedGB ?? r.memUsedGb),
    memTotalGB: num(r.memTotalGB ?? r.memTotalGb),
    swapPct: num(r.swapPct),
    uptimeSec: num(r.uptimeSec ?? r.uptime),
    gpus: gpusRaw.map((g) => {
      const gr = (g || {}) as Record<string, unknown>;
      return {
        name: typeof gr.name === 'string' ? gr.name : 'GPU',
        utilPct: num(gr.utilPct ?? gr.util),
        memUsedMB: num(gr.memUsedMB ?? gr.vramUsedMB),
        memTotalMB: num(gr.memTotalMB ?? gr.vramTotalMB),
        tempC: num(gr.tempC ?? gr.temp),
        powerW: num(gr.powerW ?? gr.power),
      };
    }),
  };
}

export function normalizeStorage(raw: unknown): HubStorageMount[] {
  const arr = Array.isArray(raw)
    ? raw
    : raw && typeof raw === 'object' && Array.isArray((raw as { mounts?: unknown[] }).mounts)
      ? (raw as { mounts: unknown[] }).mounts
      : [];
  return arr
    .map((m): HubStorageMount | null => {
      const mr = (m || {}) as Record<string, unknown>;
      const mount = typeof mr.mount === 'string' ? mr.mount : typeof mr.target === 'string' ? mr.target : '';
      if (!mount) return null;
      return {
        mount,
        sizeGB: num(mr.sizeGB ?? mr.sizeGb),
        usedGB: num(mr.usedGB ?? mr.usedGb),
        availGB: num(mr.availGB ?? mr.availGb),
        usePct: num(mr.usePct ?? mr.pct),
      };
    })
    .filter((x): x is HubStorageMount => x !== null);
}

export function normalizeBackups(raw: unknown): HubBackupEntry[] {
  if (raw && typeof raw === 'object' && !Array.isArray(raw)) {
    const obj = raw as Record<string, unknown>;
    if ('last' in obj || 'backupCount' in obj) {
      const last = obj.last && typeof obj.last === 'object' ? (obj.last as Record<string, unknown>) : null;
      const lastExitOk = typeof obj.lastExitOk === 'boolean' ? obj.lastExitOk : null;
      const backupCount = num(obj.backupCount);
      const retainDays = num(obj.retainDays);
      const sizeKB = last ? num(last.sizeKB) : null;
      const parts: string[] = [];
      if (sizeKB !== null) {
        parts.push(sizeKB >= 1024 ? `${(sizeKB / 1024).toFixed(1)} MB` : `${Math.round(sizeKB)} KB`);
      }
      if (backupCount !== null) {
        parts.push(`${backupCount} snapshot${backupCount === 1 ? '' : 's'}${retainDays !== null ? ` (${retainDays}d retain)` : ''}`);
      }
      const ok = lastExitOk !== null ? lastExitOk : Boolean(last);
      const status = lastExitOk === true ? 'ok' : lastExitOk === false ? 'failed' : last ? 'ok' : 'none';
      return [
        {
          name: typeof last?.name === 'string' ? last.name : 'tritium-backup',
          ok,
          status,
          lastRun: typeof last?.at === 'string' ? last.at : null,
          detail: parts.length > 0 ? parts.join(' · ') : null,
        },
      ];
    }
  }
  const arr = Array.isArray(raw)
    ? raw
    : raw && typeof raw === 'object' && Array.isArray((raw as { backups?: unknown[] }).backups)
      ? (raw as { backups: unknown[] }).backups
      : raw && typeof raw === 'object' && Array.isArray((raw as { jobs?: unknown[] }).jobs)
        ? (raw as { jobs: unknown[] }).jobs
        : [];
  return arr.map((b, i) => {
    const br = (b || {}) as Record<string, unknown>;
    return {
      name: typeof br.name === 'string' ? br.name : typeof br.id === 'string' ? br.id : `backup-${i + 1}`,
      ok: typeof br.ok === 'boolean' ? br.ok : br.status === 'ok' || br.status === 'success' || br.status === 'pass',
      status: typeof br.status === 'string' ? br.status : undefined,
      lastRun: typeof br.lastRun === 'string' ? br.lastRun : typeof br.mtime === 'string' ? br.mtime : null,
      detail: typeof br.detail === 'string' ? br.detail : typeof br.file === 'string' ? br.file : null,
    };
  });
}

export function normalizeAlerts(raw: unknown): HubAlert[] {
  const arr = Array.isArray(raw)
    ? raw
    : raw && typeof raw === 'object' && Array.isArray((raw as { alerts?: unknown[] }).alerts)
      ? (raw as { alerts: unknown[] }).alerts
      : [];
  return arr.map((a) => {
    const ar = (a || {}) as Record<string, unknown>;
    const kind = typeof ar.kind === 'string' ? ar.kind : null;
    const level =
      typeof ar.level === 'string'
        ? ar.level
        : kind === 'down'
          ? 'error'
          : kind === 'up'
            ? 'ok'
            : kind ?? 'info';
    const message =
      typeof ar.message === 'string'
        ? ar.message
        : typeof ar.text === 'string'
          ? ar.text
          : typeof ar.title === 'string'
            ? ar.title
            : JSON.stringify(ar).slice(0, 120);
    return {
      id: typeof ar.id === 'string' ? ar.id : undefined,
      service: typeof ar.service === 'string' ? ar.service : undefined,
      level,
      message,
      ts: typeof ar.ts === 'string' ? ar.ts : typeof ar.at === 'string' ? ar.at : null,
    };
  });
}

export function normalizeServices(catalogRaw: unknown, statusRaw: unknown): HubService[] {
  const catalog = Array.isArray(catalogRaw)
    ? catalogRaw
    : catalogRaw && typeof catalogRaw === 'object' && Array.isArray((catalogRaw as { services?: unknown[] }).services)
      ? (catalogRaw as { services: unknown[] }).services
      : [];
  const probes = Array.isArray(statusRaw)
    ? statusRaw
    : statusRaw && typeof statusRaw === 'object' && Array.isArray((statusRaw as { services?: unknown[] }).services)
      ? (statusRaw as { services: unknown[] }).services
      : [];
  const probeMap = new Map<string, Record<string, unknown>>();
  for (const p of probes) {
    const pr = (p || {}) as Record<string, unknown>;
    if (typeof pr.id === 'string') probeMap.set(pr.id, pr);
  }
  return catalog
    .map((c): HubService | null => {
      const cr = (c || {}) as Record<string, unknown>;
      const id = typeof cr.id === 'string' ? cr.id : '';
      if (!id) return null;
      const p = probeMap.get(id);
      const rawStatus = p?.status;
      const status: ServiceStatus =
        rawStatus === 'up' || rawStatus === 'down' || rawStatus === 'degraded' ? rawStatus : 'unknown';
      return {
        id,
        name: typeof cr.name === 'string' ? cr.name : id,
        cat: typeof cr.cat === 'string' ? cr.cat : 'Other',
        desc: typeof cr.desc === 'string' ? cr.desc : undefined,
        url: typeof cr.url === 'string' ? cr.url : null,
        lanUrl: typeof cr.port === 'number' ? `http://192.168.4.196:${cr.port}` : null,
        port: num(cr.port) ?? undefined,
        unit: typeof cr.unit === 'string' ? cr.unit : null,
        status,
        latencyMs: num(p?.latencyMs),
        code: num(p?.code),
      };
    })
    .filter((x): x is HubService => x !== null);
}

function authHeaders(mcpKey?: string): HeadersInit {
  return mcpKey?.trim() ? { Authorization: `Bearer ${mcpKey.trim()}` } : {};
}

export async function fetchSession(baseUrl: string, mcpKey?: string): Promise<HubSession> {
  return fetchJson<HubSession>(`${baseUrl}/api/session`, { headers: authHeaders(mcpKey) });
}

export async function loginHub(baseUrl: string, passphrase: string): Promise<HubSession> {
  return fetchJson<HubSession>(`${baseUrl}/api/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ passphrase }),
  });
}

export async function fetchAnnouncement(baseUrl: string, mcpKey?: string): Promise<Announcement> {
  return fetchJson<Announcement>(`${baseUrl}/api/announcement`, { headers: authHeaders(mcpKey) });
}

export async function saveAnnouncement(
  baseUrl: string,
  payload: Pick<Announcement, 'title' | 'message' | 'level' | 'enabled'>,
  mcpKey?: string,
): Promise<Announcement> {
  return fetchJson<Announcement>(`${baseUrl}/api/announcement`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json', ...authHeaders(mcpKey) },
    body: JSON.stringify(payload),
  });
}

export async function fetchServiceLogs(baseUrl: string, serviceId: string, lines = 40, mcpKey?: string): Promise<string> {
  const data = await fetchJson<{ lines?: string[]; log?: string; text?: string }>(
    `${baseUrl}/api/logs?id=${encodeURIComponent(serviceId)}&lines=${lines}`,
    { headers: authHeaders(mcpKey) },
  );
  if (typeof data.log === 'string') return data.log;
  if (typeof data.text === 'string') return data.text;
  if (Array.isArray(data.lines)) return data.lines.join('\n');
  return JSON.stringify(data, null, 2);
}

export async function fetchDashboard(baseUrl: string, mcpKey?: string): Promise<DashboardSnapshot> {
  const headers = authHeaders(mcpKey);
  const results = await Promise.allSettled([
    fetchJson<unknown>(`${baseUrl}/api/vitals`, { headers }),
    fetchJson<unknown>(`${baseUrl}/api/storage`, { headers }),
    fetchJson<unknown>(`${baseUrl}/api/backups`, { headers }),
    fetchJson<unknown>(`${baseUrl}/api/alerts`, { headers }),
    fetchJson<unknown>(`${baseUrl}/api/services`, { headers }),
    fetchJson<unknown>(`${baseUrl}/api/status`, { headers }),
    fetchJson<Announcement>(`${baseUrl}/api/announcement`, { headers }),
  ]);

  const any401 = results.some(
    (r) => r.status === 'rejected' && r.reason instanceof HubHttpError && r.reason.status === 401,
  );
  const allFailed = results.every((r) => r.status === 'rejected');
  const firstErr = results.find((r) => r.status === 'rejected');
  const errMsg =
    firstErr && firstErr.status === 'rejected'
      ? firstErr.reason instanceof Error
        ? firstErr.reason.message
        : String(firstErr.reason)
      : null;

  const vitals = results[0].status === 'fulfilled' ? normalizeVitals(results[0].value) : null;
  const storage = results[1].status === 'fulfilled' ? normalizeStorage(results[1].value) : [];
  const backups = results[2].status === 'fulfilled' ? normalizeBackups(results[2].value) : [];
  const alerts = results[3].status === 'fulfilled' ? normalizeAlerts(results[3].value) : [];
  const services =
    results[4].status === 'fulfilled'
      ? normalizeServices(results[4].value, results[5].status === 'fulfilled' ? results[5].value : [])
      : [];
  const announcement = results[6].status === 'fulfilled' ? results[6].value : null;

  return {
    online: !allFailed,
    authRequired: any401,
    error: any401 ? 'Sign in required to read Tritium Hub API.' : allFailed ? errMsg : null,
    vitals,
    storage,
    backups,
    alerts,
    services,
    announcement,
  };
}
