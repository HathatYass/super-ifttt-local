// i18n mínimo desde el MVP: claves planas, interpolación {var}, fallback a español.
// v1: en.json completo + selector de idioma en Ajustes (ui_language).
import es from './es.json';
import en from './en.json';
import type { Language } from '../api/types';

const DICTS: Record<Language, Record<string, string>> = { es, en };
export const i18n = $state({ lang: 'es' as Language });

export function t(key: string, vars?: Record<string, string | number>): string {
  const s = DICTS[i18n.lang][key] ?? (es as Record<string, string>)[key] ?? key;
  return vars ? s.replace(/\{(\w+)\}/g, (_, k: string) => String(vars[k] ?? `{${k}}`)) : s;
}

export function setLanguage(lang: Language | undefined): void {
  lang = lang && lang in DICTS ? lang : 'es'; // un ajuste ausente o raro no puede romper la UI
  i18n.lang = lang;
  document.documentElement.lang = lang;
}

export const fmtTime = (ms: number) =>
  new Intl.DateTimeFormat(i18n.lang, { hour: '2-digit', minute: '2-digit', second: '2-digit' }).format(ms);
export const fmtDateTime = (ms: number) =>
  new Intl.DateTimeFormat(i18n.lang, { dateStyle: 'short', timeStyle: 'short' }).format(ms);
