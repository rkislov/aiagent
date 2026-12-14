const {contextBridge, ipcRenderer, webUtils} = require('electron');

async function invoke(channel, ...args) {
  const reply = await ipcRenderer.invoke(channel, ...args);
  if (reply.error) throw new Error(reply.error);
  return reply.value;
}

contextBridge.exposeInMainWorld('desktop', {
  settings: () => invoke('settings:read'),
  saveSettings: fields => invoke('settings:save', fields),
  setTheme: theme => invoke('settings:theme', theme),
  localModels: () => invoke('settings:local-models'),
  remoteModels: () => invoke('settings:remote-models'),
  directModels: () => invoke('settings:direct-models'),
  chooseDocuments: () => invoke('documents:choose'),
  dropDocuments: (...files) => invoke('documents:drop', files.map(file => webUtils.getPathForFile(file))),
  invalidate: () => invoke('privacy:invalidate'),
  prepare: input => invoke('privacy:prepare', input),
  conceal: input => invoke('privacy:conceal', input),
  process: input => invoke('privacy:send', input),
  saveWord: () => invoke('privacy:save'),
  copyResult: () => invoke('privacy:copy'),
  chat: input => invoke('chat:send', input),
  cancel: () => invoke('cancel'),
  onStatus: callback => ipcRenderer.on('status', (_event, text) => callback(text)),
});
