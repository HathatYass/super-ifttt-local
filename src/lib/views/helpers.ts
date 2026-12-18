// Lógica pura de las pantallas Historial, Contraseñas, Licencia y Ajustes (cubierta por vitest).
import type { ExecStatus, LicenseStatus, SecretRefInfo } from '../api/types';

// ───────────────────────────── historial ─────────────────────────────

/** 850 → "850 ms" · 12_400 → "12,4 s" · 125_000 → "2 min 5 s" · 3_726_000 → "1 h 2 min" */
export function formatDuration(ms: number | null | undefined, lang = 'es'): string {
  if (ms == null || ms < 0) return '—';
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const s = ms / 1000;
  if (s < 60) return `${new Intl.NumberFormat(lang, { maximumFractionDigits: 1 }).format(s)} s`;
  const total = Math.round(s);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const sec = total % 60;
  return h > 0 ? `${h} h ${m} min` : `${m} min${sec ? ` ${sec} s` : ''}`;
}

export const TERMINAL: readonly ExecStatus[] = ['success', 'failed', 'timeout', 'skipped', 'cancelled'];
export const FILTER_STATUSES: readonly ExecStatus[] = ['success', 'failed', 'timeout', 'skipped', 'cancelled', 'running'];

/** Clave i18n del motivo legible para un código de error/omisión del motor. */
export function reasonKey(code: string | null | undefined): string | null {
  if (!code) return null;
  if (code.startsWith('LICENSE_')) return 'reason.LICENSE';
  return `reason.${code}`;
}

// ───────────────────────────── contraseñas ─────────────────────────────

export const SECRET_KINDS = ['smtp', 'http', 'sqlite', 'generic'] as const;
export type SecretKind = (typeof SECRET_KINDS)[number];

/** Mismo patrón que secret_resolver.py y commands.rs: ^secret://[a-z0-9_-]{1,32}/[a-z0-9_.-]{1,64}$ */
export const SECRET_REF_RE = /^secret:\/\/([a-z0-9_-]{1,32})\/([a-z0-9_.-]{1,64})$/;

/** "Oficina Central (SMTP)" → "oficina-central-smtp" (sin tildes, solo [a-z0-9_.-]). */
export function slugify(label: string): string {
  return label
    .normalize('NFD').replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9_.-]+/g, '-')
    .replace(/^[-.]+|[-.]+$/g, '')
    .slice(0, 64);
}

export const buildSecretRef = (kind: SecretKind, name: string) => `secret://${kind}/${name}`;

export interface SecretForm { kind: SecretKind; name: string; label: string; value: string }

/** Devuelve errores por campo (clave i18n). Vacío = válido. */
export function validateSecretForm(f: SecretForm, existing: SecretRefInfo[], editingRef: string | null): Map<string, string> {
  const errs = new Map<string, string>();
  if (!f.label.trim()) errs.set('label', 'common.required');
  else if (f.label.length > 80) errs.set('label', 'secrets.err.label_long');
  if (!f.name) errs.set('name', 'common.required');
  else if (!SECRET_REF_RE.test(buildSecretRef(f.kind, f.name))) errs.set('name', 'secrets.err.name_format');
  else if (!editingRef && existing.some((s) => s.ref === buildSecretRef(f.kind, f.name))) errs.set('name', 'secrets.err.exists');
  if (!f.value) errs.set('value', 'common.required');
  else if ([...f.value].length < 4) errs.set('value', 'secrets.err.value_short');
  else if (new TextEncoder().encode(f.value).length > 8192) errs.set('value', 'secrets.err.value_long');
  return errs;
}

export function parseSecretRef(ref: string): { kind: string; name: string } | null {
  const m = SECRET_REF_RE.exec(ref);
  return m ? { kind: m[1]!, name: m[2]! } : null;
}

// ───────────────────────────── licencia ─────────────────────────────

export type Tone = 'ok' | 'warn' | 'danger';

export function licenseTone(l: LicenseStatus): Tone {
  if (!l.can_execute) return 'danger';
  if (l.read_only) return 'warn';
  if (l.mode === 'trial' && (l.trial_days_left ?? 0) <= 3) return 'warn';
  return 'ok';
}

export interface UsageRow { key: 'rules' | 'plugins' | 'executions_today'; used: number; limit: number; pct: number; tone: Tone }

/** limit 0 = sin límite (pct 0). Aviso ≥ 80 %, peligro ≥ 100 %. */
export function usageRows(l: LicenseStatus): UsageRow[] {
  const u = l.usage ?? { rules: 0, plugins: 0, executions_today: 0 };
  const pairs: [UsageRow['key'], number, number][] = [
    ['rules', u.rules, l.limits.max_rules],
    ['plugins', u.plugins, l.limits.max_plugins],
    ['executions_today', u.executions_today, l.limits.max_executions_per_day],
  ];
  return pairs.map(([key, used, limit]) => {
    const pct = limit > 0 ? Math.min(100, Math.round((used / limit) * 100)) : 0;
    return { key, used, limit, pct, tone: limit > 0 && used >= limit ? 'danger' : pct >= 80 ? 'warn' : 'ok' };
  });
}

/** Rápido y sin red: misma forma que valida commands.rs (3 segmentos base64url). */
export function looksLikeJwt(token: string): boolean {
  const t = token.trim();
  return t.length > 20 && t.length <= 8192 && /^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/.test(t);
}

/** Código de equipo en grupos de 8 para dictarlo o leerlo sin errores. */
export const groupCode = (code: string, size = 8) => code.match(new RegExp(`.{1,${size}}`, 'g'))?.join(' ') ?? '';

export function formatGrace(seconds: number | null | undefined): { days: number; hours: number } {
  const s = Math.max(0, seconds ?? 0);
  return { days: Math.floor(s / 86_400), hours: Math.floor((s % 86_400) / 3600) };
}
