// Cambio de tema en tiempo de ejecución = una clase en <html>.
//   Oficina → <html data-theme="office">          (tokens en :root)
//   Hacker  → <html class="hacker" data-theme="hacker">
//
// Fuente de verdad: settings.ui_theme en SQLite (motor).
// Caché: localStorage, leída ANTES de montar la app para que el primer
// fotograma ya salga con el tema correcto (el motor puede tardar en arrancar).
import { ipc } from '../api/ipc';
import type { Theme } from '../api/types';

const CACHE_KEY = 'superifttt.theme';

export const theme = $state({ current: readCached() });

function readCached(): Theme {
  try {
    return localStorage.getItem(CACHE_KEY) === 'hacker' ? 'hacker' : 'office';
  } catch {
    return 'office';
  }
}

/** Aplica el tema al DOM. Síncrono, idempotente, sin transiciones (evita parpadeos). */
export function applyTheme(t: Theme): void {
  const html = document.documentElement;
  html.classList.add('theme-switching');
  html.classList.toggle('hacker', t === 'hacker');
  html.dataset.theme = t;
  // Retira la clase tras el siguiente fotograma: los cambios de color no se animan.
  requestAnimationFrame(() => requestAnimationFrame(() => html.classList.remove('theme-switching')));
}

export async function setTheme(t: Theme, opts: { persist?: boolean } = {}): Promise<void> {
  theme.current = t;
  applyTheme(t);
  try { localStorage.setItem(CACHE_KEY, t); } catch { /* modo privado: da igual */ }
  if (opts.persist !== false) await ipc.setSetting('ui_theme', t);
}

export const toggleTheme = () => setTheme(theme.current === 'office' ? 'hacker' : 'office');

/** Al recibir los ajustes del motor: si difieren de la caché, manda el motor. */
export function syncThemeFromSettings(t: Theme | undefined): void {
  if (t && t !== theme.current) void setTheme(t, { persist: false });
}
