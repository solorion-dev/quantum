import { describe, expect, it, vi, afterEach } from 'vitest';
import { listMail, MailClientError } from './mail';

afterEach(() => {
  vi.restoreAllMocks();
});

describe('mail MCP client', () => {
  it('fails closed with not_configured when no MCP key is set', async () => {
    await expect(listMail('https://hub.solorion.dev', '')).rejects.toBeInstanceOf(MailClientError);
  });

  it('sends JSON-RPC quantum_mail_list with Bearer key and parses response', async () => {
    const mockFetch = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          jsonrpc: '2.0',
          id: 1,
          result: {
            content: [
              {
                type: 'text',
                text: JSON.stringify({
                  mailbox: 'scott@solorion.dev',
                  messages: [{ uid: 42, subject: 'Tritium Daily Brief', from: 'reeve@solorion.dev', date: '2026-12-28', flags: [] }],
                }),
              },
            ],
          },
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    );
    const res = await listMail('https://hub.solorion.dev', 'test-key-placeholder', 'INBOX', 10);
    expect(res.mailbox).toBe('scott@solorion.dev');
    expect(res.messages[0].uid).toBe(42);
    expect(res.messages[0].unread).toBe(true);
    const body = JSON.parse(String(mockFetch.mock.calls[0][1]?.body));
    expect(body.params.name).toBe('quantum_mail_list');
  });
});
