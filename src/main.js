'use strict';
const { app, BrowserWindow, ipcMain } = require('electron');
const path = require('node:path');
const { TradingEngine } = require('./engine/engine');

let engine; let win;

function createWindow() {
  win = new BrowserWindow({
    width: 1000, height: 680, title: 'Algo Trading',
    webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, nodeIntegration: false, sandbox: true },
  });
  win.loadFile(path.join(__dirname, 'renderer', 'index.html'));
}

app.whenReady().then(() => {
  engine = new TradingEngine();
  engine.on('update', (s) => win && !win.isDestroyed() && win.webContents.send('update', s));
  ipcMain.handle('engine:start', () => { engine.start(); return true; });
  ipcMain.handle('engine:pause', () => { engine.pause(); return true; });
  createWindow();
  engine.feed.start(); // prices stream always; strategy trades only when started
  app.on('activate', () => BrowserWindow.getAllWindows().length === 0 && createWindow());
});
app.on('window-all-closed', () => { engine && engine.stop(); app.quit(); });
