import { describe, expect, it } from 'vitest';
import {
  buildSecretRef, formatDuration, formatGrace, groupCode, licenseTone, looksLikeJwt, parseSecretRef, reasonKey,
  slugify, usageRows, validateSecretForm,
} from '../../src/lib/views/helpers';
import type { LicenseStatus, SecretRefInfo } from '../../src/lib/api/types';

const lic = (over: Partial<LicenseStatus> = {}): LicenseStatus => ({
  mode: 'licensed', plan: 'basic', limits: { max_rules: 25, max_plugins: 4, max_executions_per_day: 2000 },
  customer: null, expires_at_ms: null, trial_days_left: null, grace_remaining_s: null, reason: null,
  can_execute: true, read_only: false, usage: { rules: 20, plugins: 4, executions_today: 10 }, ...over,
});

describe('historial', () => {
  it.each([
    [null, '—'], [-1, '—'], [850, '850 ms'], [12_400, '12,4 s'], [60_000, '1 min'], [125_000, '2 min 5 s'],
    [3_726_000, '1 h 2 min'],
  ])('formatDuration(%s) = %s', (ms, out) => expect(formatDuration(ms, 'es')).toBe(out));

  it('reasonKey agrupa los motivos de licencia', () => {
    expect(reasonKey('LICENSE_DAILY_LIMIT')).toBe('reason.LICENSE');
    expect(reasonKey('CONDITIONS_FALSE')).toBe('reason.CONDITIONS_FALSE');
    expect(reasonKey(null)).toBeNull();
  });
});

describe('contraseñas', () => {
  it('slugify produce identificadores válidos para secret://', () => {
    expect(slugify('Correo de la Oficina (SMTP)')).toBe('correo-de-la-oficina-smtp');
    expect(slugify('  Ñandú.Contraseña ')).toBe('nandu.contrasena');
    expect(slugify('x'.repeat(100))).toHaveLength(64);
  });

  it('referencias: construir y analizar con la misma gramática que el motor', () => {
    expect(buildSecretRef('smtp', 'oficina')).toBe('secret://smtp/oficina');
    expect(parseSecretRef('secret://http/erp.v2')).toEqual({ kind: 'http', name: 'erp.v2' });
    expect(parseSecretRef('secret://HTTP/erp')).toBeNull();
  });

  const existing: SecretRefInfo[] = [
    { ref: 'secret://smtp/oficina', kind: 'smtp', label: 'x', backend: 'wincred', used_by: 0, last_used_at: null },
  ];

  it('validación del formulario', () => {
    const ok = { kind: 'smtp' as const, name: 'nuevo', label: 'Nuevo', value: 'pw-1' };
    expect(validateSecretForm(ok, existing, null).size).toBe(0);
    expect(validateSecretForm({ ...ok, name: 'oficina' }, existing, null).get('name')).toBe('secrets.err.exists');
    expect(validateSecretForm({ ...ok, name: 'oficina' }, existing, 'secret://smtp/oficina').size).toBe(0); // reemplazar
    expect(validateSecretForm({ ...ok, name: 'Con Espacios' }, existing, null).get('name')).toBe('secrets.err.name_format');
    expect(validateSecretForm({ ...ok, value: '' }, existing, null).get('value')).toBe('common.required');
    expect(validateSecretForm({ ...ok, value: 'abc' }, existing, null).get('value')).toBe('secrets.err.value_short');
    expect(validateSecretForm({ ...ok, value: 'é'.repeat(4097) }, existing, null).get('value')).toBe('secrets.err.value_long'); // bytes, no caracteres
    expect(validateSecretForm({ ...ok, label: ' ' }, existing, null).get('label')).toBe('common.required');
  });
});

describe('licencia', () => {
  it('tono según estado', () => {
    expect(licenseTone(lic())).toBe('ok');
    expect(licenseTone(lic({ mode: 'trial', trial_days_left: 2 }))).toBe('warn');
    expect(licenseTone(lic({ mode: 'grace_readonly', read_only: true }))).toBe('warn');
    expect(licenseTone(lic({ mode: 'expired', can_execute: false, read_only: true }))).toBe('danger');
  });

  it('consumo: ≥80 % aviso, en el límite peligro, 0 = sin límite', () => {
    const rows = usageRows(lic({ limits: { max_rules: 25, max_plugins: 4, max_executions_per_day: 0 } }));
    expect(rows.map((r) => [r.key, r.pct, r.tone])).toEqual([
      ['rules', 80, 'warn'], ['plugins', 100, 'danger'], ['executions_today', 0, 'ok'],
    ]);
  });

  it('sin usage (evento engine.ready) no revienta', () => {
    expect(usageRows(lic({ usage: undefined })).every((r) => r.used === 0)).toBe(true);
  });

  it('forma de JWT antes de enviarlo', () => {
    expect(looksLikeJwt(' eyJhbGciOiJFZERTQSJ9.eyJzdWIiOiJDLTEifQ.c2lnbmF0dXJh ')).toBe(true);
    expect(looksLikeJwt('hola')).toBe(false);
    expect(looksLikeJwt('a.b.c d')).toBe(false);
  });

  it('código de equipo agrupado y margen de gracia', () => {
    expect(groupCode('abcdefghijkl', 4)).toBe('abcd efgh ijkl');
    expect(formatGrace(2 * 86_400 + 3 * 3600 + 59)).toEqual({ days: 2, hours: 3 });
    expect(formatGrace(null)).toEqual({ days: 0, hours: 0 });
  });
});
