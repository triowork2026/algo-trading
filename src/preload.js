'use strict';
const { contextBridge, ipcRenderer } = require('electron');
contextBridge.exposeInMainWorld('algo', {
  start: () => ipcRenderer.invoke('engine:start'),
  pause: () => ipcRenderer.invoke('engine:pause'),
  onUpdate: (cb) => ipcRenderer.on('update', (_e, s) => cb(s)),
});
