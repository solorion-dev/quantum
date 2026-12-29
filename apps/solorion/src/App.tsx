import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { Activity, LayoutGrid, Mail, CheckSquare, Megaphone, Settings as SettingsIcon } from 'lucide-react';
import {
  activeHubUrl,
  activeTrackerUrl,
  APP_RELEASE,
  loadSettings,
  saveSettings,
  type SolorionSettings,
} from './api/config';
import { fetchDashboard, type Announcement, type DashboardSnapshot } from './api/hub';
import { DashboardScreen } from './screens/DashboardScreen';
import { ServicesScreen } from './screens/ServicesScreen';
import { MailScreen } from './screens/MailScreen';
import { TasksScreen } from './screens/TasksScreen';
import { UpdatesScreen } from './screens/UpdatesScreen';
import { SettingsScreen } from './screens/SettingsScreen';

export type NavTab = 'dashboard' | 'services' | 'mail' | 'tasks' | 'updates' | 'settings';

const NAV_ITEMS: { id: NavTab; label: string; shortLabel: string; icon: ReactNode }[] = [
  { id: 'dashboard', label: 'Dashboard', shortLabel: 'Home', icon: <Activity size={18} /> },
  { id: 'services', label: 'Services', shortLabel: 'Apps', icon: <LayoutGrid size={18} /> },
  { id: 'tasks', label: 'Tasks', shortLabel: 'Tasks', icon: <CheckSquare size={18} /> },
  { id: 'mail', label: 'Mail', shortLabel: 'Mail', icon: <Mail size={18} /> },
  { id: 'updates', label: 'Updates', shortLabel: 'Updates', icon: <Megaphone size={18} /> },
  { id: 'settings', label: 'Settings', shortLabel: 'Set', icon: <SettingsIcon size={18} /> },
];

export default function App() {
  const [settings, setSettings] = useState<SolorionSettings>(() => loadSettings());
  const [tab, setTab] = useState<NavTab>('dashboard');
  const [dashboard, setDashboard] = useState<DashboardSnapshot | null>(null);
  const [loading, setLoading] = useState(false);

  const hubUrl = activeHubUrl(settings);
  const trackerUrl = activeTrackerUrl(settings);

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', settings.theme);
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', settings.theme === 'light' ? '#FAF9F5' : '#0A0B0E');
  }, [settings.theme]);

  const updateSettings = useCallback((next: SolorionSettings) => {
    setSettings(next);
    saveSettings(next);
  }, []);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const snap = await fetchDashboard(hubUrl, settings.mcpKey);
      setDashboard(snap);
    } finally {
      setLoading(false);
    }
  }, [hubUrl, settings.mcpKey]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  function onAnnouncementSaved(next: Announcement) {
    setDashboard((prev) =>
      prev
        ? { ...prev, announcement: next }
        : {
            online: true,
            authRequired: false,
            error: null,
            vitals: null,
            storage: [],
            backups: [],
            alerts: [],
            services: [],
            announcement: next,
          },
    );
  }

  return (
    <div className="app-shell">
      {/* Desktop / Windows sidebar */}
      <aside className="sidebar" aria-label="Primary navigation">
        <div className="wordmark">
          <span>SOLORION</span>
          <span className="wordmark-dot">.</span>
        </div>
        <nav className="side-nav">
          {NAV_ITEMS.map((item) => (
            <button
              key={item.id}
              type="button"
              className={`nav-btn ${tab === item.id ? 'active' : ''}`}
              onClick={() => setTab(item.id)}
              aria-current={tab === item.id ? 'page' : undefined}
            >
              {item.icon}
              <span>{item.label}</span>
            </button>
          ))}
        </nav>
        <div className="side-foot">
          <div className="status-row">
            <span className={`dot ${dashboard?.online ? 'ok' : dashboard?.authRequired ? 'warn' : 'err'}`} />
            <span>{dashboard?.online ? 'Tritium live' : dashboard?.authRequired ? 'Sign in needed' : 'Disconnected'}</span>
          </div>
          <div className="release-pill" title={APP_RELEASE}>
            {APP_RELEASE}
          </div>
        </div>
      </aside>

      {/* Mobile / Android top bar */}
      <header className="mobile-topbar">
        <div className="wordmark">
          <span>SOLORION</span>
          <span className="wordmark-dot">.</span>
        </div>
        <span className={`badge ${dashboard?.online ? 'ok' : dashboard?.authRequired ? 'warn' : 'err'}`}>
          <span className={`dot ${dashboard?.online ? 'ok' : dashboard?.authRequired ? 'warn' : 'err'}`} />
          {dashboard?.online ? 'Live' : dashboard?.authRequired ? 'Auth' : 'Off'}
        </span>
      </header>

      <main className="main">
        {tab === 'dashboard' && (
          <DashboardScreen hubUrl={hubUrl} data={dashboard} loading={loading} onRefresh={refresh} />
        )}
        {tab === 'services' && (
          <ServicesScreen
            hubUrl={hubUrl}
            mcpKey={settings.mcpKey}
            networkMode={settings.networkMode}
            services={dashboard?.services || []}
          />
        )}
        {tab === 'tasks' && <TasksScreen trackerUrl={trackerUrl} />}
        {tab === 'mail' && (
          <MailScreen
            hubUrl={hubUrl}
            mcpKey={settings.mcpKey}
            webmailUrl={settings.webmailUrl}
            onOpenSettings={() => setTab('settings')}
          />
        )}
        {tab === 'updates' && (
          <UpdatesScreen
            hubUrl={hubUrl}
            mcpKey={settings.mcpKey}
            current={dashboard?.announcement || null}
            onSaved={onAnnouncementSaved}
          />
        )}
        {tab === 'settings' && <SettingsScreen settings={settings} onChange={updateSettings} />}
      </main>

      {/* Mobile / Android bottom tab bar */}
      <nav className="mobile-tabbar" aria-label="Mobile navigation">
        {NAV_ITEMS.map((item) => (
          <button
            key={item.id}
            type="button"
            className={`tab-btn ${tab === item.id ? 'active' : ''}`}
            onClick={() => setTab(item.id)}
            aria-current={tab === item.id ? 'page' : undefined}
          >
            {item.icon}
            <span>{item.shortLabel}</span>
          </button>
        ))}
      </nav>
    </div>
  );
}
