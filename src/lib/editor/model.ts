// Modelo del editor Cuándo → Si → Entonces. TypeScript puro (sin Svelte),
// probado en tests/frontend/editor-model.test.ts.
import type {
  ActionStep, ConditionLeaf, ConditionNode, JsonSchema, Op, PluginManifest, RuleDefinition, TriggerType,
} from '../api/types';

// ───────────────────────────── disparadores ─────────────────────────────

export type VarType = 'string' | 'number' | 'boolean' | 'any';
export interface Variable {
  path: string;   // 'trigger.file.name'
  label: string;  // clave i18n
  type: VarType;
}

export interface TriggerMeta {
  type: TriggerType;
  glyph: string;   // icono de texto: funciona igual en los dos temas
  label: string;   // clave i18n
  defaultConfig: () => Record<string, unknown>;
  variables: Variable[];
}

const NOW_VARS: Variable[] = [
  { path: 'now.iso', label: 'var.now.iso', type: 'string' },
  { path: 'now.ms', label: 'var.now.ms', type: 'number' },
];

export const TRIGGERS: TriggerMeta[] = [
  {
    type: 'file_watch', glyph: '▤', label: 'trigger.file_watch',
    defaultConfig: () => ({ path: '', patterns: ['*.*'], events: ['created'], recursive: false, debounce_ms: 1000 }),
    variables: [
      { path: 'trigger.file.path', label: 'var.file.path', type: 'string' },
      { path: 'trigger.file.name', label: 'var.file.name', type: 'string' },
      { path: 'trigger.file.stem', label: 'var.file.stem', type: 'string' },
      { path: 'trigger.file.ext', label: 'var.file.ext', type: 'string' },
      { path: 'trigger.file.dir', label: 'var.file.dir', type: 'string' },
      { path: 'trigger.file.event', label: 'var.file.event', type: 'string' },
    ],
  },
  {
    type: 'cron', glyph: '◷', label: 'trigger.cron',
    defaultConfig: () => ({ expr: '0 9 * * 1-5' }),
    variables: [{ path: 'trigger.scheduled_for', label: 'var.scheduled_for', type: 'string' }],
  },
  {
    type: 'interval', glyph: '↻', label: 'trigger.interval',
    defaultConfig: () => ({ seconds: 300 }),
    variables: [{ path: 'trigger.seconds', label: 'var.seconds', type: 'number' }],
  },
  {
    type: 'hotkey', glyph: '⌨', label: 'trigger.hotkey',
    defaultConfig: () => ({ accelerator: 'ctrl+alt+1' }),
    variables: [{ path: 'trigger.accelerator', label: 'var.accelerator', type: 'string' }],
  },
  { type: 'startup', glyph: '⏻', label: 'trigger.startup', defaultConfig: () => ({ delay_s: 30 }), variables: [] },
  { type: 'manual', glyph: '▶', label: 'trigger.manual', defaultConfig: () => ({}), variables: [] },
];

export const triggerMeta = (t: TriggerType): TriggerMeta => TRIGGERS.find((m) => m.type === t)!;

// ───────────────────────────── operadores ─────────────────────────────

export const OPS_BY_TYPE: Record<VarType, Op[]> = {
  string: ['eq', 'ne', 'contains', 'not_contains', 'starts_with', 'ends_with', 'matches', 'in', 'is_empty', 'exists'],
  number: ['eq', 'ne', 'gt', 'gte', 'lt', 'lte', 'in', 'exists'],
  boolean: ['eq', 'ne', 'exists'],
  any: ['eq', 'ne', 'contains', 'exists', 'is_empty'],
};
export const UNARY_OPS: ReadonlySet<Op> = new Set(['exists', 'is_empty']);

// ───────────────────────────── regla nueva ─────────────────────────────

export function newDefinition(trigger: TriggerType = 'manual'): RuleDefinition {
  return {
    schema: 1,
    trigger: { type: trigger, config: triggerMeta(trigger).defaultConfig() },
    actions: [],
    policy: { concurrency: 'skip', timeout_s: 900 },
  };
}

/** Reglas guardadas sin «policy» (es opcional para el motor) → mismos valores por defecto que el motor. */
export function normalizeDefinition(def: RuleDefinition): RuleDefinition {
  def.policy = { concurrency: 'skip', timeout_s: 900, ...(def.policy ?? {}) };
  return def;
}

export function setTrigger(def: RuleDefinition, type: TriggerType): void {
  if (def.trigger.type === type) return;
  def.trigger = { type, config: triggerMeta(type).defaultConfig() };
}

// ───────────────────────────── pasos (Entonces) ─────────────────────────────

export function nextStepId(actions: ActionStep[]): string {
  const used = new Set(actions.map((a) => a.id));
  for (let n = 1; ; n++) if (!used.has(`a${n}`)) return `a${n}`;
}

export function defaultParams(schema: JsonSchema): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [k, s] of Object.entries(schema.properties ?? {})) {
    if (s.default !== undefined) out[k] = s.default;
    else if (schema.required?.includes(k) && s.type === 'string' && !s['x-secret']) out[k] = '';
  }
  return out;
}

export function addStep(def: RuleDefinition, m: PluginManifest): ActionStep {
  const step: ActionStep = { id: nextStepId(def.actions), plugin: m.id, params: defaultParams(m.params_schema) };
  def.actions.push(step);
  return step;
}

export function moveStep(def: RuleDefinition, index: number, delta: -1 | 1): boolean {
  const to = index + delta;
  if (to < 0 || to >= def.actions.length) return false;
  const [s] = def.actions.splice(index, 1);
  def.actions.splice(to, 0, s!);
  return true;
}

export function removeStep(def: RuleDefinition, index: number): void {
  def.actions.splice(index, 1);
}

/** Antes de enviar: quita null/undefined/'' de opciones y parámetros (los inputs vacíos
 *  producen null y el JSON Schema del motor los rechazaría como tipo incorrecto). */
export function cleanDefinition(def: RuleDefinition): RuleDefinition {
  // JSON y no structuredClone: def puede ser un proxy $state de Svelte (no clonable).
  const out = JSON.parse(JSON.stringify(def)) as RuleDefinition;
  const empty = (v: unknown) => v === null || v === undefined || v === '' || (typeof v === 'number' && Number.isNaN(v));
  for (const a of out.actions) {
    for (const k of ['timeout_s', 'retries', 'retry_backoff_s'] as const) if (empty(a[k])) delete a[k];
    if (!a.continue_on_error) delete a.continue_on_error;
    for (const [k, v] of Object.entries(a.params)) if (v === null || v === undefined) delete a.params[k];
  }
  if (out.conditions === undefined) delete out.conditions;
  return out;
}

// ───────────────────────────── variables / plantillas ─────────────────────────────

const TPL = /\{\{\s*([A-Za-z0-9_.\-]+)\s*\}\}/g;

/** Variables utilizables en el paso `stepIndex`: disparador, now y salidas de pasos ANTERIORES. */
export function availableVariables(
  def: RuleDefinition, stepIndex: number, manifests: Map<string, PluginManifest>,
): Variable[] {
  const vars = [...triggerMeta(def.trigger.type).variables, ...NOW_VARS];
  def.actions.slice(0, stepIndex).forEach((a) => {
    const props = manifests.get(a.plugin)?.output_schema.properties ?? {};
    for (const [k, s] of Object.entries(props)) {
      const t = s.type === 'integer' || s.type === 'number' ? 'number' : s.type === 'boolean' ? 'boolean' : s.type === 'string' ? 'string' : 'any';
      vars.push({ path: `steps.${a.id}.output.${k}`, label: `${a.id} · ${k}`, type: t });
    }
  });
  return vars;
}

function templatesIn(v: unknown, acc: string[] = []): string[] {
  if (typeof v === 'string') for (const m of v.matchAll(TPL)) acc.push(m[1]!);
  else if (Array.isArray(v)) v.forEach((x) => templatesIn(x, acc));
  else if (v && typeof v === 'object') Object.values(v).forEach((x) => templatesIn(x, acc));
  return acc;
}

/** Referencias {{...}} que apuntan a variables inexistentes o a pasos posteriores/borrados. */
export function brokenReferences(def: RuleDefinition, manifests: Map<string, PluginManifest>): Map<string, string[]> {
  const out = new Map<string, string[]>();
  def.actions.forEach((a, i) => {
    const valid = new Set(availableVariables(def, i, manifests).map((v) => v.path));
    const bad = templatesIn(a.params).filter((p) => !valid.has(p));
    if (bad.length) out.set(a.id, [...new Set(bad)]);
  });
  return out;
}

// ───────────────────────────── condiciones (Si) ─────────────────────────────
// La UI trabaja con grupos explícitos; el JSON del motor usa all/any/not.

export interface CondGroup {
  kind: 'group';
  mode: 'all' | 'any';
  negate: boolean;
  items: CondItem[];
}
export type CondItem = CondGroup | (ConditionLeaf & { kind: 'leaf' });

export const MAX_UI_DEPTH = 3;

export function emptyGroup(mode: 'all' | 'any' = 'all'): CondGroup {
  return { kind: 'group', mode, negate: false, items: [] };
}

export function fromJson(node: ConditionNode | undefined): CondGroup {
  if (!node) return emptyGroup();
  const conv = (n: ConditionNode): CondItem => {
    if ('all' in n) return { kind: 'group', mode: 'all', negate: false, items: n.all.map(conv) };
    if ('any' in n) return { kind: 'group', mode: 'any', negate: false, items: n.any.map(conv) };
    if ('not' in n) {
      const inner = conv(n.not);
      return inner.kind === 'group'
        ? { ...inner, negate: !inner.negate }
        : { kind: 'group', mode: 'all', negate: true, items: [inner] };
    }
    return { kind: 'leaf', field: n.field, op: n.op, ...(n.value !== undefined ? { value: n.value } : {}) };
  };
  const root = conv(node);
  return root.kind === 'group' ? root : { kind: 'group', mode: 'all', negate: false, items: [root] };
}

/** Devuelve undefined si no hay condiciones (= «siempre»). */
export function toJson(group: CondGroup): ConditionNode | undefined {
  const conv = (it: CondItem): ConditionNode | undefined => {
    if (it.kind === 'leaf') {
      const { kind: _k, ...leaf } = it;
      if (UNARY_OPS.has(leaf.op)) delete leaf.value;
      return leaf;
    }
    const kids = it.items.map(conv).filter((x): x is ConditionNode => x !== undefined);
    if (!kids.length) return undefined;
    const node: ConditionNode = it.mode === 'all' ? { all: kids } : { any: kids };
    return it.negate ? { not: node } : node;
  };
  return conv(group);
}

export function newLeaf(vars: Variable[]): CondItem {
  const v = vars[0];
  return { kind: 'leaf', field: v?.path ?? 'trigger', op: v ? OPS_BY_TYPE[v.type][0]! : 'exists', value: '' };
}

// ───────────────────────────── validación en cliente ─────────────────────────────
// Rápida y orientativa; la autoridad es validate_definition() del motor.
// Las claves usan el MISMO formato de ruta que el motor ("actions/a1/url").

export type FieldErrors = Map<string, string>;

export function validate(name: string, def: RuleDefinition, manifests: Map<string, PluginManifest>): FieldErrors {
  const e: FieldErrors = new Map();
  if (!name.trim()) e.set('name', 'editor.err.name_required');
  const c = def.trigger.config;
  switch (def.trigger.type) {
    case 'file_watch': if (!String(c.path ?? '').trim()) e.set('trigger/path', 'editor.err.required'); break;
    case 'cron': if (String(c.expr ?? '').trim().split(/\s+/).length !== 5) e.set('trigger/expr', 'editor.err.cron'); break;
    case 'interval': if (!(Number(c.seconds) >= 10)) e.set('trigger/seconds', 'editor.err.interval_min'); break;
    case 'hotkey': if (!/^((ctrl|alt|shift|super)\+)+[a-z0-9]+$/i.test(String(c.accelerator ?? ''))) e.set('trigger/accelerator', 'editor.err.hotkey'); break;
  }
  if (!def.actions.length) e.set('actions', 'editor.err.no_actions');
  const broken = brokenReferences(def, manifests);
  for (const a of def.actions) {
    const m = manifests.get(a.plugin);
    if (!m) { e.set(`actions/${a.id}`, 'editor.err.plugin_missing'); continue; }
    for (const req of m.params_schema.required ?? []) {
      const v = a.params[req];
      if (v === undefined || v === null || v === '') e.set(`actions/${a.id}/${req}`, 'editor.err.required');
    }
    for (const [k, s] of Object.entries(m.params_schema.properties ?? {})) {
      const v = a.params[k];
      if (s['x-secret'] && v && !String(v).startsWith('secret://')) e.set(`actions/${a.id}/${k}`, 'editor.err.secret_plain');
      else if (s['x-no-template'] && String(v ?? '').includes('{{')) e.set(`actions/${a.id}/${k}`, 'editor.err.no_template');
      else if (s['x-template'] === 'path-only' && /^[a-z]+:\/\/[^/?#]*\{\{/i.test(String(v ?? '')))
        e.set(`actions/${a.id}/${k}`, 'editor.err.template_host');
    }
    if (broken.has(a.id)) e.set(`actions/${a.id}`, 'editor.err.broken_ref');
  }
  return e;
}

/** "actions/a1/url: 'x' does not match ..." → Map("actions/a1/url" → mensaje). */
export function parseServerErrors(errors: string[] | undefined): FieldErrors {
  const e: FieldErrors = new Map();
  for (const line of errors ?? []) {
    const i = line.indexOf(': ');
    if (i > 0) e.set(line.slice(0, i), line.slice(i + 2));
    else e.set('_', line);
  }
  return e;
}

// ───────────────────────────── cron legible ─────────────────────────────

export const CRON_PRESETS = [
  { expr: '0 9 * * 1-5', label: 'cron.weekdays_9' },
  { expr: '0 8 * * *', label: 'cron.daily_8' },
  { expr: '0 * * * *', label: 'cron.hourly' },
  { expr: '*/15 * * * *', label: 'cron.every_15' },
  { expr: '0 9 1 * *', label: 'cron.monthly_1' },
] as const;

/** Descripción en español de los patrones habituales; null = expresión personalizada. */
export function describeCron(expr: string): string | null {
  const p = expr.trim().split(/\s+/);
  if (p.length !== 5) return null;
  const [mi, h, dom, mon, dow] = p as [string, string, string, string, string];
  const hhmm = /^\d+$/.test(mi) && /^\d+$/.test(h) ? `${h.padStart(2, '0')}:${mi.padStart(2, '0')}` : null;
  if (mi.startsWith('*/') && h === '*' && dom === '*' && mon === '*' && dow === '*') return `Cada ${mi.slice(2)} minutos`;
  if (mi === '0' && h === '*' && dom === '*' && mon === '*' && dow === '*') return 'Cada hora en punto';
  if (!hhmm || mon !== '*') return null;
  if (dom === '*' && dow === '*') return `Todos los días a las ${hhmm}`;
  if (dom === '*' && dow === '1-5') return `De lunes a viernes a las ${hhmm}`;
  if (dom === '*' && /^[0-6]$/.test(dow)) {
    const d = ['domingo', 'lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado'][Number(dow)];
    return `Cada ${d} a las ${hhmm}`;
  }
  if (/^\d+$/.test(dom) && dow === '*') return `El día ${dom} de cada mes a las ${hhmm}`;
  return null;
}
