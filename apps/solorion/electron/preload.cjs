const { contextBridge } = require('electron');

contextBridge.exposeInMainWorld('solorionDesktop', {
  platform: process.platform,
  isDesktop: true,
  appRelease: 'Solorion-v0.1-development',
});
