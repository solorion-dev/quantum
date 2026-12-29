/**
 * Read-only internal Mail client backed by hub-api MCP mail tools:
 *   quantum_mail_mailboxes, quantum_mail_list, quantum_mail_read
 *
 * Uses the user-entered MCP Bearer key stored locally in Settings.
 * Never logs or persists passwords/IMAP credentials.
 */

export type MailFolder = 'INBOX' | 'Sent' | 'Drafts' | 'Junk' | 'Trash';

export const MAIL_FOLDERS: MailFolder[] = ['INBOX', 'Sent', 'Drafts', 'Junk', 'Trash'];

export interface MailSummary {
  uid: number;
  subject: string;
  from: string;
  to?: string;
  date: string;
  unread?: boolean;
  triage?: string | null;
}

export interface MailDetail extends MailSummary {
  body: string;
  attachments?: { name: string; size?: number; contentType?: string }[];
}

export class MailClientError extends Error {
  readonly code: 'not_configured' | 'http' | 'rpc';
  constructor(code: 'not_configured' | 'http' | 'rpc', message: string) {
    super(message);
    this.name = 'MailClientError';
    this.code = code;
  }
}

export async function callMcpTool<T>(
  hubBaseUrl: string,
  mcpKey: string,
  toolName: string,
  args: Record<string, unknown> = {},
): Promise<T> {
  if (!mcpKey.trim()) {
    throw new MailClientError('not_configured', 'Add an MCP worker key in Settings to read mail in-app.');
  }
  const res = await fetch(`${hubBaseUrl.replace(/\/+$/, '')}/mcp`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'application/json, text/event-stream',
      Authorization: `Bearer ${mcpKey.trim()}`,
    },
    body: JSON.stringify({
      jsonrpc: '2.0',
      id: Date.now(),
      method: 'tools/call',
      params: { name: toolName, arguments: args },
    }),
  });
  if (!res.ok) {
    throw new MailClientError('http', `MCP gateway returned HTTP ${res.status}`);
  }
  const rawText = await res.text();
  let rpc: { result?: { content?: { type: string; text?: string }[]; isError?: boolean }; error?: { message?: string } };
  if (rawText.trim().startsWith('event:') || rawText.trim().startsWith('data:')) {
    const dataLine = rawText
      .split('\n')
      .find((l) => l.startsWith('data:'));
    rpc = JSON.parse(dataLine ? dataLine.slice(5).trim() : '{}');
  } else {
    rpc = JSON.parse(rawText);
  }
  if (rpc.error) {
    throw new MailClientError('rpc', rpc.error.message || 'MCP RPC error');
  }
  const textBlock = rpc.result?.content?.find((c) => c.type === 'text')?.text;
  if (rpc.result?.isError) {
    throw new MailClientError('rpc', textBlock || 'MCP tool returned an error');
  }
  return (textBlock ? JSON.parse(textBlock) : {}) as T;
}

export async function listMail(
  hubBaseUrl: string,
  mcpKey: string,
  folder: MailFolder = 'INBOX',
  limit = 25,
): Promise<{ mailbox?: string; messages: MailSummary[] }> {
  const data = await callMcpTool<{ mailbox?: string; messages?: unknown[] }>(
    hubBaseUrl,
    mcpKey,
    'quantum_mail_list',
    { folder, limit },
  );
  const messages: MailSummary[] = (Array.isArray(data.messages) ? data.messages : []).map((m) => {
    const mr = (m || {}) as Record<string, unknown>;
    const flags = Array.isArray(mr.flags) ? mr.flags.map(String) : [];
    return {
      uid: Number(mr.uid || 0),
      subject: String(mr.subject || '(no subject)'),
      from: String(mr.from || 'unknown'),
      to: typeof mr.to === 'string' ? mr.to : undefined,
      date: String(mr.date || ''),
      unread: !flags.includes('\\Seen'),
      triage: typeof mr.triage === 'string' ? mr.triage : null,
    };
  });
  return { mailbox: data.mailbox, messages };
}

export async function readMail(
  hubBaseUrl: string,
  mcpKey: string,
  uid: number,
  folder: MailFolder = 'INBOX',
): Promise<MailDetail> {
  const data = await callMcpTool<Record<string, unknown>>(hubBaseUrl, mcpKey, 'quantum_mail_read', { uid, folder });
  return {
    uid: Number(data.uid || uid),
    subject: String(data.subject || '(no subject)'),
    from: String(data.from || 'unknown'),
    to: typeof data.to === 'string' ? data.to : undefined,
    date: String(data.date || ''),
    body: String(data.text || data.body || ''),
    attachments: Array.isArray(data.attachments) ? (data.attachments as MailDetail['attachments']) : [],
  };
}
