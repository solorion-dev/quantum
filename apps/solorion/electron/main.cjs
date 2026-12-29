/**
 * Electron main process — Official Solorion desktop shell (Windows primary).
 * Loads the shared Vite build (dist/), matching the Android Capacitor shell.
 *
 * Security posture: contextIsolation=true, nodeIntegration=false, sandbox=true.
 * No unrestricted shell is exposed; external URLs open in the system browser.
 */
const { app, BrowserWindow, shell, Menu, nativeTheme } = require('electron');
const path = require('node:path');

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  let win = null;

  function createWindow() {
    win = new BrowserWindow({
      width: 1280,
      height: 820,
      minWidth: 390,
      minHeight: 600,
      title: 'Solorion',
      backgroundColor: nativeTheme.shouldUseDarkColors ? '#0A0B0E' : '#FAF9F5',
      autoHideMenuBar: true,
      webPreferences: {
        preload: path.join(__dirname, 'preload.cjs'),
        contextIsolation: true,
        nodeIntegration: false,
        sandbox: true,
      },
    });

    win.loadFile(path.join(__dirname, '..', 'dist', 'index.html'));

    win.webContents.setWindowOpenHandler(({ url }) => {
      if (url.startsWith('https://') || url.startsWith('http://')) {
        shell.openExternal(url);
      }
      return { action: 'deny' };
    });
  }

  const menu = Menu.buildFromTemplate([
    {
      label: 'Solorion',
      submenu: [
        { role: 'reload' },
        { role: 'forceReload' },
        { role: 'toggleDevTools' },
        { type: 'separator' },
        { role: 'quit' },
      ],
    },
    {
      label: 'Edit',
      submenu: [
        { role: 'undo' },
        { role: 'redo' },
        { type: 'separator' },
        { role: 'cut' },
        { role: 'copy' },
        { role: 'paste' },
        { role: 'selectAll' },
      ],
    },
    {
      label: 'View',
      submenu: [
        { role: 'resetZoom' },
        { role: 'zoomIn' },
        { role: 'zoomOut' },
        { role: 'togglefullscreen' },
      ],
    },
  ]);

  app.whenReady().then(() => {
    Menu.setApplicationMenu(menu);
    createWindow();
    app.on('activate', () => {
      if (BrowserWindow.getAllWindows().length === 0) createWindow();
    });
  });

  app.on('second-instance', () => {
    if (win) {
      if (win.isMinimized()) win.restore();
      win.focus();
    }
  });

  app.on('window-all-closed', () => {
    if (process.platform !== 'darwin') app.quit();
  });
}
