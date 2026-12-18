/**
 * E2E-01..E2E-07 — flujo completo con la app instalada/empaquetada en Windows.
 * Escenario de negocio: "cuando llegue una factura PDF a la carpeta, avisa al ERP por HTTP con un token".
 */
import { mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { closeMainWindow, collector, pidsOf, waitUntil } from './helpers';

describe('Super IFTTT Local — flujo completo', () => {
  const inbox = mkdtempSync(join(tmpdir(), 'facturas-'));
  let erp: Awaited<ReturnType<typeof collector>>;

  before(async () => {
    erp = await collector();
    await $('.item, .empty').waitForExist(); // la UI cargó y el motor respondió (engine.ready)
  });
  after(() => erp.close());

  it('E2E-01 arranca en prueba de 14 días con el motor como proceso hijo', async () => {
    await expect($('.license-chip')).toHaveText(expect.stringContaining('14'));
    expect(pidsOf('superifttt-engine.exe')).toHaveLength(1);
  });

  it('E2E-02 guarda un secreto sin que vuelva a la interfaz', async () => {
    await $('.tab=Contraseñas').click();
    await expect($('.tab.active')).toHaveText('Contraseñas');
    await $('button=+ Nueva contraseña').click();
    await $('#sec-kind').selectByAttribute('value', 'http');
    await $('#sec-label').setValue('ERP');
    await $('#sec-name').setValue('erp');
    await $('#sec-value').setValue('tok-e2e-123456');
    await $('button=Guardar contraseña').click();
    await expect($('.secret-row*=secret://http/erp')).toBeDisplayed();
    expect(await browser.getPageSource()).not.toContain('tok-e2e-123456');
  });

  it('E2E-03 crea la regla Cuándo(carpeta) → Si(.pdf) → Entonces(HTTP) y la activa', async () => {
    await $('.tab=Reglas').click();
    await $('.sidebar .btn-primary').click();
    await $('[aria-label="Nombre de la regla"]').setValue('Facturas al ERP');
    await $('.type*=Llega un archivo').click();
    await $('#tw-path').setValue(inbox);
    await $('button*=Añadir condición').click();
    await $('[aria-label="campo"]').selectByAttribute('value', 'trigger.file.ext');
    await $('[aria-label="operador"]').selectByAttribute('value', 'eq');
    await $('[aria-label="valor"]').setValue('.pdf');
    await $('button=+ Añadir acción').click();
    await $('.pick*=Petición HTTP').click();
    // ids del formulario: p-<id del paso>-<parámetro> (SchemaForm)
    await $('#p-a1-url').setValue(`${erp.url}/facturas`);
    await $('#p-a1-bearer_token').selectByAttribute('value', 'secret://http/erp');
    await $('button=Guardar').click();
    await expect($('.item*=Facturas al ERP')).toBeDisplayed();
    await $('.editor [role="switch"]').click();
    await expect($('.editor [role="switch"]')).toHaveAttribute('aria-checked', 'true');
  });

  it('E2E-04 un PDF dispara la regla; un .txt no; el token llega al servidor pero no al log', async () => {
    writeFileSync(join(inbox, 'nota.txt'), 'x');
    writeFileSync(join(inbox, 'F-0042.pdf'), '%PDF-1.4');
    const hit = await waitUntil(() => erp.hits.find((h) => h.path === '/facturas'));
    expect(hit?.auth).toBe('Bearer tok-e2e-123456');
    await $('.logs').waitForDisplayed();
    await waitUntil(async () => (await $('.logs').getText()).includes('completada'));
    expect(await $('.logs').getText()).not.toContain('tok-e2e-123456');
    expect(erp.hits.filter((h) => h.path === '/facturas')).toHaveLength(1); // .txt filtrado por la condición
  });

  it('E2E-05 el tema Hacker se aplica en caliente y persiste tras reiniciar', async () => {
    // Con ventanas de menos de 1180 px el selector de la barra superior se oculta: se usa
    // el de Ajustes, que siempre está visible.
    await $('.tab=Ajustes').click();
    for (const o of await $$('.opt=Hacker')) {
      if (await o.isDisplayed()) { await o.click(); break; }
    }
    expect(await browser.execute(() => document.documentElement.classList.contains('hacker'))).toBe(true);
    await browser.reloadSession(); // reinicia la app (mismo APPDATA)
    await $('.item').waitForExist();
    expect(await browser.execute(() => document.documentElement.classList.contains('hacker'))).toBe(true);
  });

  it('E2E-06 cerrar la ventana la oculta en la bandeja y el motor sigue ejecutando', async () => {
    const before = erp.hits.length;
    const [app] = pidsOf('SuperIFTTT.exe');
    if (app === undefined) throw new Error('SuperIFTTT.exe no está en ejecución');
    closeMainWindow(app); // → ocultar en la bandeja, no salir
    await new Promise((r) => setTimeout(r, 1500));
    expect(pidsOf('SuperIFTTT.exe')).toEqual([app]);
    expect(pidsOf('superifttt-engine.exe')).toHaveLength(1);
    writeFileSync(join(inbox, 'F-0043.pdf'), '%PDF-1.4');
    await waitUntil(() => erp.hits.length > before);
  });

  it('E2E-07 matar la app no deja motor huérfano (Job Object + watchdog)', async () => {
    const [app] = pidsOf('SuperIFTTT.exe');
    if (app === undefined) throw new Error('SuperIFTTT.exe no está en ejecución');
    process.kill(app, 'SIGKILL'); // TerminateProcess
    await waitUntil(() => pidsOf('superifttt-engine.exe').length === 0, 10_000);
  });
});
