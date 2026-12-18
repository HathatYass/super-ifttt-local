// UI-01..UI-06: flujo del editor y temas contra el frontend real en modo mock (sin Tauri ni motor).
// Uso:  pnpm dev:mock &   node tests/ui/editor-flow.ui.mjs   [BASE_URL=http://localhost:5173]
// Corre en Linux/CI en segundos; el E2E con la app empaquetada está en tests/e2e (Windows).
import { createRequire } from 'node:module';
// CommonJS: respeta NODE_PATH (Playwright global del runner) y node_modules del proyecto
const { chromium } = createRequire(import.meta.url)('playwright');
import assert from 'node:assert/strict';

const BASE = process.env.BASE_URL ?? 'http://localhost:5173/';
const results = [];
async function test(name, fn) {
  try { await fn(); results.push(['OK  ', name]); }
  catch (e) { results.push(['FAIL', name + '\n      ' + e.message.split('\n')[0]]); }
}

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
const pageErrors = [];
page.on('pageerror', (e) => pageErrors.push(e.message));
await page.goto(BASE);
await page.waitForSelector('.item');

await test('UI-01 crear regla: Cuándo → Entonces, validación y guardado', async () => {
  const before = await page.locator('.item').count();
  await page.locator('.sidebar .btn-primary').click();
  const save = page.locator('.btn-primary', { hasText: 'Guardar' });
  assert.equal(await save.isDisabled(), true);                                 // sin cambios no se guarda
  await page.getByLabel('Nombre de la regla').fill('Aviso de prueba UI');
  await save.click();                                                          // sin acciones → error en el bloque
  await page.getByText('Añade al menos una acción').waitFor();
  await page.locator('.type', { hasText: 'Solo manual' }).click();
  await page.getByRole('button', { name: '+ Añadir acción' }).click();
  await page.locator('.pick').filter({ hasText: /notificaci/i }).first().click();
  await page.getByLabel('Título').fill('Hola {{now.iso}}');
  await page.locator('.btn-primary', { hasText: 'Guardar' }).click();
  await page.waitForFunction((n) => document.querySelectorAll('.item').length === n, before + 1);
  assert.ok(await page.locator('.item', { hasText: 'Aviso de prueba UI' }).isVisible());
  assert.equal(await page.locator('.chip.unsaved').count(), 0);
});

await test('UI-02 regla existente: árbol de condiciones anidado se muestra', async () => {
  await page.locator('.item').first().click();
  await page.waitForSelector('.step');
  assert.ok(await page.getByLabel('operador').count() >= 2);
});

await test('UI-03 cambio de tema en caliente: clase en <html> y caché local', async () => {
  await page.locator('.opt', { hasText: 'Hacker' }).click();
  assert.equal(await page.evaluate(() => document.documentElement.classList.contains('hacker')), true);
  assert.equal(await page.evaluate(() => localStorage.getItem('superifttt.theme')), 'hacker');
});

await test('UI-04 Hacker: radio 0, sombra sólida sin blur, botón BAJA al pulsar', async () => {
  const btn = page.locator('.sidebar .btn-primary');
  const box = await btn.boundingBox();
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.waitForTimeout(250);  // transición de 120 ms
  const s = await btn.evaluate((el) => { const c = getComputedStyle(el); return [c.borderRadius, c.boxShadow, c.transform]; });
  await page.mouse.up();
  assert.equal(s[0], '0px');
  assert.match(s[1], /^rgb\(57, 255, 20\) \d+px \d+px 0px/);
  assert.equal(s[2], 'matrix(1, 0, 0, 1, 0, 4)');
});

await test('UI-05 el tema sobrevive a recargar sin parpadeo (aplicado antes de montar)', async () => {
  await page.reload();
  assert.equal(await page.evaluate(() => document.documentElement.classList.contains('hacker')), true);
  await page.locator('.opt', { hasText: 'Oficina' }).click();
  const s = await page.locator('.sidebar .btn-primary').evaluate((el) => getComputedStyle(el).borderRadius);
  assert.equal(s, '8px');
});

await test('UI-07 Historial: filtros, detalle con pasos y enlace a la regla', async () => {
  await page.locator('.tab', { hasText: 'Historial' }).click();
  await page.waitForSelector('tbody tr');
  assert.equal(await page.locator('tbody tr').count(), 50);                     // primera página
  await page.getByRole('button', { name: 'Cargar más' }).click();
  await page.waitForFunction(() => document.querySelectorAll('tbody tr').length === 60);
  await page.getByLabel('Filtrar por estado').selectOption('failed');
  await page.waitForFunction(() => [...document.querySelectorAll('tbody tr')].every((r) => r.textContent.includes('Error')));
  await page.locator('tbody tr').first().click();
  await page.getByText('Pasos', { exact: true }).waitFor();
  assert.ok(await page.locator('.step-rec .error-text').first().isVisible());  // el paso fallido muestra su error
  await page.locator('.detail .link').click();
  assert.equal(await page.locator('.tab.active').innerText(), 'Reglas');
  assert.ok(await page.locator('.editor').isVisible());
});

await test('UI-08 Contraseñas: validación, alta sin eco del valor y borrado bloqueado si está en uso', async () => {
  await page.locator('.tab', { hasText: 'Contraseñas' }).click();
  await page.getByRole('button', { name: '+ Nueva contraseña' }).click();
  await page.getByLabel('Nombre', { exact: true }).fill('API del Banco Ñ');
  assert.equal(await page.locator('#sec-name').inputValue(), 'api-del-banco-n');   // identificador automático
  await page.getByRole('button', { name: 'Guardar contraseña' }).click();
  await page.getByText('Obligatorio').waitFor();                                   // falta el valor
  await page.getByLabel('Valor').fill('tok-UI-secreto-987');
  assert.equal(await page.locator('#sec-value').getAttribute('type'), 'password');
  await page.getByRole('button', { name: 'Guardar contraseña' }).click();
  await page.getByText('Guardada como secret://smtp/api-del-banco-n.').waitFor();
  await page.locator('.secret-row', { hasText: 'secret://smtp/api-del-banco-n' }).waitFor();
  assert.ok(!(await page.content()).includes('tok-UI-secreto-987'));              // el valor no queda en el DOM
  const inUse = page.locator('.secret-row', { hasText: 'secret://smtp/oficina' }).getByRole('button', { name: 'Eliminar' });
  assert.equal(await inUse.isDisabled(), true);
});

await test('UI-09 Licencia: consumo, código de equipo y activación', async () => {
  await page.locator('.license-chip').click();
  assert.equal(await page.locator('.tab.active').innerText(), 'Licencia');
  await page.getByText('Prueba gratuita').waitFor();
  assert.equal(await page.locator('[role="meter"]').count(), 3);
  await page.locator('.code-box').waitFor();
  await page.locator('#lic-key').fill('esto no es una clave');
  await page.getByRole('button', { name: 'Activar' }).click();
  await page.getByText('Eso no parece una clave de licencia').waitFor();          // validado antes de enviarlo
  await page.locator('#lic-key').fill('eyJhbGciOiJFZERTQSJ9.eyJzdWIiOiJDLTEifQ.c2lnbmF0dXJh');
  await page.getByRole('button', { name: 'Activar' }).click();
  await page.getByText('Licencia pro activada.').waitFor();
  assert.match(await page.locator('.license-chip').innerText(), /Licencia pro/);
});

await test('UI-10 Ajustes: rango validado, guardado inmediato e idioma en caliente', async () => {
  await page.locator('.tab', { hasText: 'Ajustes' }).click();
  await page.locator('#set-conc').fill('99');
  await page.locator('#set-conc').press('Tab');
  await page.getByText('Debe ser un número entre 1 y 32').waitFor();
  await page.locator('#set-conc').fill('4');
  await page.locator('#set-conc').press('Tab');
  await page.getByText('Guardado').first().waitFor();
  await page.getByLabel('Idioma').selectOption('en');
  await page.locator('.tab', { hasText: 'Settings' }).waitFor();                // la UI cambia de idioma al momento
  await page.locator('#set-lang').selectOption('es');
  await page.locator('.tab', { hasText: 'Ajustes' }).waitFor();
  await page.locator('.tab', { hasText: 'Reglas' }).click();
});

await test('UI-11 ventana mínima (960 px): la barra superior no desborda', async () => {
  await page.setViewportSize({ width: 960, height: 700 });
  const [sw, cw] = await page.evaluate(() => { const t = document.querySelector('.topbar'); return [t.scrollWidth, t.clientWidth]; });
  assert.ok(sw <= cw, `desborda ${sw} > ${cw}`);
  await page.setViewportSize({ width: 1440, height: 1000 });
});

await test('UI-12 los 7 plugins del MVP: formularios con etiquetas y selector de archivo/carpeta', async () => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.locator('.tab', { hasText: 'Reglas' }).click();
  await page.locator('.sidebar .btn-primary').click();
  await page.locator('.type', { hasText: 'Solo manual' }).click();
  const names = ['Archivos y carpetas', 'Petición HTTP', 'Enviar email', 'Mostrar notificación', 'Ejecutar script',
                 'Consulta SQLite', 'Leer texto de imagen (OCR)'];
  for (const name of names) {
    await page.getByRole('button', { name: '+ Añadir acción' }).click();
    await page.locator('.pick', { hasText: name }).click();
  }
  assert.equal(await page.locator('.step').count(), names.length);
  // Ninguna etiqueta muestra la clave técnica (image_path, json_body, script_path…)
  const labels = await page.locator('.form > .field > label').allInnerTexts();
  const raw = labels.filter((l) => /^[a-z]+(_[a-z]+)+\s*\*?$/.test(l.trim()));
  assert.deepEqual(raw, []);
  // Examinar…: origen/destino, script y carpeta de trabajo, base SQLite, imagen OCR
  assert.equal(await page.getByRole('button', { name: 'Examinar…' }).count(), 6);
  // Campos secretos: selector de referencias, nunca un input de texto
  assert.equal(await page.locator('select', { has: page.locator('option', { hasText: 'secret://smtp/oficina' }) }).count(), 3);
});

await test('UI-06 sin errores de JavaScript en toda la sesión', async () => {
  assert.deepEqual(pageErrors, [], pageErrors.join(' ¦ '));
});

await browser.close();
for (const [s, n] of results) console.log(s, n);
process.exit(results.some(([s]) => s === 'FAIL') ? 1 : 0);
