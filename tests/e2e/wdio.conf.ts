/**
 * E2E con la app EMPAQUETADA (SuperIFTTT.exe + motor Nuitka) vía tauri-driver + msedgedriver.
 * Solo Windows (CI: job package-windows). Requiere `cargo install tauri-driver`.
 * Uso:  pnpm test:e2e     (requiere build\app y build\engine de scripts\build_*.ps1)
 */
import { spawn, type ChildProcess } from 'node:child_process';
import { cpSync, existsSync, mkdirSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

// package.json tiene "type": "module": no existe __dirname.
const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const STAGE = join(ROOT, 'build', 'stage');
let driver: ChildProcess | undefined;

// Perfil aislado: SUPERIFTTT_DATA_DIR apunta a una carpeta temporal → BD, logs y prueba de 14 días limpios.
export const E2E_APPDATA = mkdtempSync(join(tmpdir(), 'sift-e2e-'));

export const config: WebdriverIO.Config = {
  runner: 'local',
  specs: ['./specs/**/*.e2e.ts'],
  maxInstances: 1, // una sola instancia: la app es single-instance
  hostname: '127.0.0.1',
  port: 4444,
  capabilities: [{
    // WebdriverIO 9 pide WebDriver BiDi por defecto; tauri-driver/msedgedriver con WebView2
    // solo hablan el protocolo clásico.
    'wdio:enforceWebDriverClassic': true,
    // @ts-expect-error capacidad propia de tauri-driver
    'tauri:options': {
      // build\stage reproduce EXACTAMENTE la carpeta instalada ({app}): ver onPrepare.
      application: join(STAGE, 'SuperIFTTT.exe'),
    },
  }],
  framework: 'mocha',
  reporters: ['spec'],
  mochaOpts: { ui: 'bdd', timeout: 120_000 },
  waitforTimeout: 15_000,

  onPrepare() {
    // La app busca el motor en <carpeta del exe>\engine y Tesseract en <carpeta>\tesseract,
    // como en {app} tras instalar. Se monta esa disposición a partir de los builds.
    rmSync(STAGE, { recursive: true, force: true });
    mkdirSync(STAGE, { recursive: true });
    cpSync(join(ROOT, 'build', 'app', 'SuperIFTTT.exe'), join(STAGE, 'SuperIFTTT.exe'));
    cpSync(join(ROOT, 'build', 'engine'), join(STAGE, 'engine'), { recursive: true });
    if (existsSync(join(ROOT, 'vendor', 'tesseract'))) {
      cpSync(join(ROOT, 'vendor', 'tesseract'), join(STAGE, 'tesseract'), { recursive: true });
    }
    // tauri-driver lanza la app con este entorno (hereda el del proceso). %APPDATA% NO sirve:
    // Windows lo resuelve por API; la app respeta SUPERIFTTT_DATA_DIR para aislar el perfil.
    process.env.SUPERIFTTT_DATA_DIR = join(E2E_APPDATA, 'SuperIFTTT');
    // El motor compilado usa siempre el Administrador de credenciales (el del runner es desechable).
  },
  beforeSession() {
    // En CI, msedgedriver de la versión exacta de WebView2 (paso «msedgedriver de la versión…»).
    const native = process.env.EDGEDRIVER_EXE;
    driver = spawn('tauri-driver', native ? ['--native-driver', native] : [],
      { stdio: [null, process.stdout, process.stderr] });
  },
  // Captura de pantalla de cada prueba fallida (se sube como artefacto en CI).
  async afterTest(test, _context, { passed }) {
    if (passed) return;
    const dir = join(ROOT, 'build', 'e2e-shots');
    mkdirSync(dir, { recursive: true });
    const name = test.title.replace(/[^\w-]+/g, '_').slice(0, 80);
    await browser.saveScreenshot(join(dir, `${name}.png`)).catch(() => undefined);
    // Lo que había en pantalla, en el propio registro del CI.
    const info = await browser.execute(() => ({
      size: `${window.innerWidth}x${window.innerHeight}`,
      active: document.querySelector('.tab.active')?.textContent ?? null,
      text: document.body.innerText.slice(0, 1200),
    })).catch((e: unknown) => ({ error: String(e) }));
    console.log(`[E2E-DIAG] ${test.title}\n${JSON.stringify(info, null, 1)}`);
  },
  afterSession() {
    driver?.kill();
  },
};
