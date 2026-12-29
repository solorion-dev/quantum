import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/react';
import App from './App';

beforeEach(() => {
  localStorage.clear();
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
    const url = String(input);
    if (url.includes('/api/vitals')) {
      return new Response(JSON.stringify({ cpuPct: 18, nproc: 24, memPct: 50, memUsedGB: 38, memTotalGB: 75, swapPct: 90, uptimeSec: 86400, gpus: [] }), { status: 200 });
    }
    if (url.includes('/api/items')) {
      return new Response(JSON.stringify({ ok: true, total: 2, filtered: 2, counts: { in_progress: 2 }, items: [] }), { status: 200 });
    }
    if (url.includes('/api/announcement')) {
      return new Response(JSON.stringify({ title: 'Notice', message: 'All systems nominal.', level: 'info', enabled: true, updatedAt: '2026-12-28T00:00:00Z', updatedBy: 'scott' }), { status: 200 });
    }
    return new Response(JSON.stringify([]), { status: 200 });
  });
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('Solorion App shell', () => {
  it('renders Dashboard and navigates across all 6 MVP tabs', async () => {
    render(<App />);
    expect(await screen.findByText('Tritium Dashboard')).toBeInTheDocument();
    expect(screen.getAllByText('Solorion-v0.1-development').length).toBeGreaterThan(0);

    const nav = within(screen.getByRole('complementary', { name: /Primary navigation/i }));

    fireEvent.click(nav.getByRole('button', { name: /^Services$/i }));
    expect(screen.getByText('Services & Apps')).toBeInTheDocument();

    fireEvent.click(nav.getByRole('button', { name: /^Tasks$/i }));
    expect(await screen.findByText('Tracker Tasks')).toBeInTheDocument();

    fireEvent.click(nav.getByRole('button', { name: /^Mail$/i }));
    expect(screen.getByText('Internal Mail')).toBeInTheDocument();

    fireEvent.click(nav.getByRole('button', { name: /^Updates$/i }));
    expect(screen.getByText('Updates & Info Messages')).toBeInTheDocument();

    fireEvent.click(nav.getByRole('button', { name: /^Settings$/i }));
    expect(screen.getByRole('heading', { name: 'Settings' })).toBeInTheDocument();

    // Theme switch works
    fireEvent.click(screen.getByRole('button', { name: /Solorion Light/i }));
    expect(document.documentElement.getAttribute('data-theme')).toBe('light');
  });
});
