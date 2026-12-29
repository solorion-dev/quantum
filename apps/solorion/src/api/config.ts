export const APP_NAME = 'Solorion';
export const APP_VERSION = '0.1.0';
export const APP_CHANNEL = 'development' as const;
export const APP_RELEASE = 'Solorion-v0.1-development';

export type NetworkMode = 'tailnet' | 'lan';
export type ThemeMode = 'dark' | 'light';

export interface SolorionSettings {
  hubTailnetUrl: string;
  hubLanUrl: string;
  trackerTailnetUrl: string;
  trackerLanUrl: string;
  webmailUrl: string;
  networkMode: NetworkMode;
  theme: ThemeMode;
  mcpKey: string;
}

export const DEFAULT_SETTINGS: SolorionSettings = {
  hubTailnetUrl: 'https://hub.solorion.dev',
  hubLanUrl: 'https://tritium-linux.fairy-chinstrap.ts.net',
  trackerTailnetUrl: 'https://tritium-linux.fairy-chinstrap.ts.net:8443',
  trackerLanUrl: 'http://192.168.4.196:7654',
  webmailUrl: 'https://mail.solorion.dev',
  networkMode: 'tailnet',
  theme: 'dark',
  mcpKey: '',
};

const STORAGE_KEY = 'solorion.settings.v1';

export function normalizeUrl(url: string): string {
  return url.trim().replace(/\/+$/, '');
}

export function loadSettings(): SolorionSettings {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return { ...DEFAULT_SETTINGS };
    const parsed = JSON.parse(raw) as Partial<SolorionSettings>;
    return {
      hubTailnetUrl: typeof parsed.hubTailnetUrl === 'string' ? parsed.hubTailnetUrl : DEFAULT_SETTINGS.hubTailnetUrl,
      hubLanUrl: typeof parsed.hubLanUrl === 'string' ? parsed.hubLanUrl : DEFAULT_SETTINGS.hubLanUrl,
      trackerTailnetUrl: typeof parsed.trackerTailnetUrl === 'string' ? parsed.trackerTailnetUrl : DEFAULT_SETTINGS.trackerTailnetUrl,
      trackerLanUrl: typeof parsed.trackerLanUrl === 'string' ? parsed.trackerLanUrl : DEFAULT_SETTINGS.trackerLanUrl,
      webmailUrl: typeof parsed.webmailUrl === 'string' ? parsed.webmailUrl : DEFAULT_SETTINGS.webmailUrl,
      networkMode: parsed.networkMode === 'lan' ? 'lan' : 'tailnet',
      theme: parsed.theme === 'light' ? 'light' : 'dark',
      mcpKey: typeof parsed.mcpKey === 'string' ? parsed.mcpKey : '',
    };
  } catch {
    return { ...DEFAULT_SETTINGS };
  }
}

export function saveSettings(settings: SolorionSettings): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(settings));
  } catch {
    // Ignore storage quota errors in restricted WebViews.
  }
}

export function activeHubUrl(s: SolorionSettings): string {
  return normalizeUrl(s.networkMode === 'lan' ? s.hubLanUrl : s.hubTailnetUrl);
}

export function activeTrackerUrl(s: SolorionSettings): string {
  return normalizeUrl(s.networkMode === 'lan' ? s.trackerLanUrl : s.trackerTailnetUrl);
}
