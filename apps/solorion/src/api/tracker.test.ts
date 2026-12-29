import { describe, expect, it, vi, afterEach } from 'vitest';
import { fetchTrackerItems, updateTrackerItem } from './tracker';

afterEach(() => {
  vi.restoreAllMocks();
});

describe('tracker API client', () => {
  it('fetches filtered items from /api/items', async () => {
    const spy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          ok: true,
          total: 918,
          filtered: 1,
          counts: { in_progress: 1 },
          items: [{ id: 'TRK-0001', kind: 'task', title: 'Test', status: 'in_progress', priority: 'high', assignee: 'scott', due_at: null, points: 3, updated_at: '2026-12-28T00:00:00Z' }],
        }),
        { status: 200 },
      ),
    );
    const res = await fetchTrackerItems('https://tritium-linux.fairy-chinstrap.ts.net:8443', { status: 'in_progress', q: 'TRK-0001' });
    expect(res.total).toBe(918);
    expect(spy.mock.calls[0][0]).toContain('/api/items?');
    expect(spy.mock.calls[0][0]).toContain('status=in_progress');
  });

  it('posts validated update to /api/item/:id/update', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          ok: true,
          item: { id: 'TRK-0001', kind: 'task', title: 'Updated', status: 'done', priority: 'high', assignee: 'scott', due_at: null, points: 3, updated_at: '2026-12-28T01:00:00Z' },
        }),
        { status: 200 },
      ),
    );
    const updated = await updateTrackerItem('http://127.0.0.1:7654', 'TRK-0001', { status: 'done' });
    expect(updated.status).toBe('done');
  });
});
