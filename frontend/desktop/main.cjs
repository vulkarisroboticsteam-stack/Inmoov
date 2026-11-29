const { app, BrowserWindow, dialog, ipcMain, shell } = require('electron');
const { autoUpdater } = require('electron-updater');
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const net = require('node:net');
const path = require('node:path');

const RELEASES_URL = 'https://github.com/vulkarisroboticsteam-stack/Inmoov/releases/latest';

app.setName('InMoov Hub');
app.setAppUserModelId('com.vulkaris.inmoovhub');

const hasSingleInstance = app.requestSingleInstanceLock();
if (!hasSingleInstance) app.quit();

let backendProcess = null;
let backendLog = null;
let backendFailure = null;
let serverUrl = null;
let mainWindow = null;
let updateReady = false;

autoUpdater.autoDownload = true;
autoUpdater.autoInstallOnAppQuit = false;
autoUpdater.allowPrerelease = false;

function sendUpdateStatus(status) {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('updates:status', status);
  }
}

autoUpdater.on('checking-for-update', () => {
  sendUpdateStatus({ status: 'checking' });
});

autoUpdater.on('update-available', (info) => {
  updateReady = false;
  sendUpdateStatus({ status: 'available', version: info.version });
});

autoUpdater.on('update-not-available', (info) => {
  sendUpdateStatus({ status: 'not-available', version: info.version });
});

autoUpdater.on('download-progress', (progress) => {
  sendUpdateStatus({
    status: 'downloading',
    percent: progress.percent,
    transferred: progress.transferred,
    total: progress.total,
  });
});

autoUpdater.on('update-downloaded', (info) => {
  updateReady = true;
  sendUpdateStatus({ status: 'downloaded', version: info.version });
});

autoUpdater.on('error', (error) => {
  sendUpdateStatus({ status: 'error', message: error.message || 'Falha ao verificar atualizações.' });
});

ipcMain.handle('desktop:get-info', () => ({
  version: app.getVersion(),
  platform: process.platform,
  isPackaged: app.isPackaged,
}));

ipcMain.handle('updates:check', async () => {
  if (!app.isPackaged) {
    return { ok: false, message: 'A atualização está disponível nas versões instaladas do aplicativo.' };
  }
  if (process.platform === 'darwin') {
    return { ok: false, manual: true, message: 'No macOS, abra a release para baixar o instalador.' };
  }

  try {
    await autoUpdater.checkForUpdates();
    return { ok: true };
  } catch (error) {
    const message = error.message || 'Não foi possível consultar as releases do GitHub.';
    sendUpdateStatus({ status: 'error', message });
    return { ok: false, message };
  }
});

ipcMain.handle('updates:install', () => {
  if (!updateReady) {
    return { ok: false, message: 'O download da atualização ainda não terminou.' };
  }
  autoUpdater.quitAndInstall(false, true);
  return { ok: true };
});

ipcMain.handle('updates:open-release', async () => {
  await shell.openExternal(RELEASES_URL);
  return { ok: true };
});

function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function findFreePort() {
  return new Promise((resolve, reject) => {
    const probe = net.createServer();
    probe.once('error', reject);
    probe.listen(0, '127.0.0.1', () => {
      const { port } = probe.address();
      probe.close((error) => (error ? reject(error) : resolve(port)));
    });
  });
}

function startBackend(port) {
  const binaryName = process.platform === 'win32' ? 'inmoov-backend.exe' : 'inmoov-backend';
  const executable = path.join(process.resourcesPath, 'backend', binaryName);
  if (!fs.existsSync(executable)) {
    throw new Error(`O servidor do aplicativo não foi encontrado: ${executable}`);
  }

  const dataDirectory = app.getPath('userData');
  fs.mkdirSync(dataDirectory, { recursive: true });
  backendLog = fs.createWriteStream(path.join(dataDirectory, 'backend.log'), { flags: 'w' });
  backendProcess = spawn(executable, [], {
    cwd: dataDirectory,
    env: {
      ...process.env,
      INMOOV_DATA_DIR: dataDirectory,
      INMOOV_HOST: '127.0.0.1',
      INMOOV_PORT: String(port),
    },
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true,
  });
  backendProcess.stdout.pipe(backendLog);
  backendProcess.stderr.pipe(backendLog);
  backendProcess.once('error', (error) => {
    backendFailure = error;
    backendLog?.write(`Falha ao iniciar o backend: ${error.stack || error}\n`);
  });
}

async function waitForBackend(url) {
  const deadline = Date.now() + 45000;
  while (Date.now() < deadline) {
    if (backendFailure) {
      throw new Error(`Não foi possível iniciar o backend. Consulte backend.log. ${backendFailure.message}`);
    }
    if (!backendProcess || backendProcess.exitCode !== null || backendProcess.signalCode !== null) {
      throw new Error('O servidor do aplicativo foi encerrado durante a inicialização.');
    }
    try {
      const response = await fetch(`${url}/health`, { signal: AbortSignal.timeout(1500) });
      if (response.ok) return;
    } catch {
      // O servidor ainda pode estar carregando as bibliotecas de visão computacional.
    }
    await delay(350);
  }
  throw new Error('O servidor demorou demais para iniciar. Consulte backend.log na pasta de dados do aplicativo.');
}

async function openWindow(url) {
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 920,
    minWidth: 1024,
    minHeight: 700,
    show: false,
    title: 'InMoov Hub',
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      preload: path.join(__dirname, 'preload.cjs'),
    },
  });

  mainWindow.once('ready-to-show', () => mainWindow?.show());
  mainWindow.on('closed', () => {
    mainWindow = null;
  });
  await mainWindow.loadURL(url);
}

async function launchDesktopApp() {
  if (app.isPackaged) {
    const port = await findFreePort();
    serverUrl = `http://127.0.0.1:${port}`;
    startBackend(port);
    await waitForBackend(serverUrl);
  } else {
    serverUrl = process.env.INMOOV_DEV_SERVER_URL || 'http://127.0.0.1:5173';
  }
  await openWindow(serverUrl);
}

if (hasSingleInstance) {
  app.whenReady().then(launchDesktopApp).catch((error) => {
    dialog.showErrorBox('Não foi possível abrir o InMoov Hub', error.message);
    app.quit();
  });

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0 && serverUrl) {
      openWindow(serverUrl).catch((error) => dialog.showErrorBox('Erro ao abrir a janela', error.message));
    }
  });

  app.on('before-quit', () => {
    backendProcess?.kill();
    backendLog?.end();
  });

  app.on('window-all-closed', () => {
    if (process.platform !== 'darwin') app.quit();
  });
}
