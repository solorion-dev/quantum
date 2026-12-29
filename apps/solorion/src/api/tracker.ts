/**
 * Self-hosted Tracker client (system of record: /mnt/fast/tracker/tracker.db
 * served by tracker-board.service on :7654 / Tailscale :8443).
 */

export const TRACKER_STATUSES = [
  'in_progress',
  'in_review',
  'blocked',
  'planned',
  'done',
  'backlog',
  'cancelled',
] as const;

export type TrackerStatus = (typeof TRACKER_STATUSES)[number];

export interface TrackerItem {
  id: string;
  kind: string;
  title: string;
  status: string;
  priority: string;
  assignee: string | null;
  due_at: string | null;
  points: number | null;
  updated_at: string | null;
  stale?: boolean;
  body?: string | null;
}

export interface TrackerListResponse {
  ok: boolean;
  total: number;
  filtered: number;
  counts: Record<string, number>;
  items: TrackerItem[];
}

export async function fetchTrackerItems(
  baseUrl: string,
  opts: { status?: string; q?: string; limit?: number } = {},
): Promise<TrackerListResponse> {
  const params = new URLSearchParams();
  if (opts.status && opts.status !== 'all') params.set('status', opts.status);
  if (opts.q?.trim()) params.set('q', opts.q.trim());
  params.set('limit', String(opts.limit ?? 80));
  const res = await fetch(`${baseUrl.replace(/\/+$/, '')}/api/items?${params.toString()}`);
  if (!res.ok) throw new Error(`Tracker returned HTTP ${res.status}`);
  return (await res.json()) as TrackerListResponse;
}

export async function fetchTrackerItem(baseUrl: string, id: string): Promise<TrackerItem> {
  const res = await fetch(`${baseUrl.replace(/\/+$/, '')}/api/item/${encodeURIComponent(id)}`);
  if (!res.ok) throw new Error(`Tracker item returned HTTP ${res.status}`);
  return (await res.json()) as TrackerItem;
}

export async function updateTrackerItem(
  baseUrl: string,
  id: string,
  patch: Partial<Pick<TrackerItem, 'title' | 'body' | 'status' | 'priority' | 'assignee' | 'due_at' | 'points'>>,
): Promise<TrackerItem> {
  const res = await fetch(`${baseUrl.replace(/\/+$/, '')}/api/item/${encodeURIComponent(id)}/update`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(patch),
  });
  const body = (await res.json()) as { ok?: boolean; item?: TrackerItem; error?: string };
  if (!res.ok || !body.ok || !body.item) {
    throw new Error(body.error || `Tracker update failed (HTTP ${res.status})`);
  }
  return body.item;
}
