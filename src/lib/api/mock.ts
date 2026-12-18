// Datos simulados para `vite --mode mock` (desarrollo de UI sin Tauri, capturas, demos).
// No se incluye en producción: Vite elimina la rama porque __MOCK_IPC__ es false.
import type {
  AppError, ExecStatus, ExecutionDetail, LicenseStatus, LogEvent, PluginInfo, Rule, SecretRefInfo,
  Settings, StepRecord,
} from './types';
import mockPlugins from './mock-plugins.json';

const now = Date.now();
const uuid = () =>
  'xxxxxxxx-xxxx-4xxx-8xxx-xxxxxxxxxxxx'.replace(/x/g, () => Math.floor(Math.random() * 16).toString(16));

// Manifiestos REALES del motor (generados por scripts/gen_mock_plugins.py).
const plugins = mockPlugins as unknown as PluginInfo[];

let secrets: SecretRefInfo[] = [
  { ref: 'secret://smtp/oficina', kind: 'smtp', label: 'Correo de la oficina', backend: 'wincred', used_by: 1, last_used_at: now - 3_600_000 },
  { ref: 'secret://http/erp', kind: 'http', label: 'API del ERP', backend: 'wincred', used_by: 0, last_used_at: null },
];

const rule = (r: Omit<Rule, 'created_at' | 'updated_at' | 'revision'>): Rule => ({
  ...r, created_at: now - 86_400_000 * 5, updated_at: now - 86_400_000, revision: 3,
});

const rules: Rule[] = [
  rule({
    id: '5f1c2a9e-1d2b-4c3a-9e8f-0a1b2c3d4e5f', name: 'Facturas escaneadas → OCR → contabilidad',
    description: 'Cuando llega una factura escaneada a la carpeta compartida, extrae el texto y lo envía a contabilidad.',
    enabled: true, trigger_type: 'file_watch', last_run_at: now - 1_800_000, last_status: 'success',
    definition: {
      schema: 1,
      trigger: { type: 'file_watch', config: { path: 'C:\\Compartido\\Facturas', patterns: ['*.png', '*.jpg'], events: ['created'], recursive: false, debounce_ms: 1000 } },
      conditions: { all: [
        { field: 'trigger.file.name', op: 'starts_with', value: 'FAC-' },
        { any: [
          { field: 'trigger.file.ext', op: 'eq', value: '.png' },
          { field: 'trigger.file.ext', op: 'eq', value: '.jpg' },
        ] },
      ] },
      actions: [
        { id: 'a1', plugin: 'ocr', params: { image_path: '{{trigger.file.path}}', lang: 'spa', psm: 3 }, timeout_s: 120, retries: 1 },
        { id: 'a2', plugin: 'email_smtp', params: {
          host: 'smtp.mipyme.es', port: 587, security: 'starttls', username: 'avisos@mipyme.es',
          password: 'secret://smtp/oficina', from_addr: 'avisos@mipyme.es', from_name: 'Super IFTTT',
          to: 'contabilidad@mipyme.es', subject: 'Nueva factura: {{trigger.file.name}}',
          body: 'Texto extraído:\n\n{{steps.a1.output.text}}', attachments: '{{trigger.file.path}}' }, retries: 3, retry_backoff_s: 30 },
      ],
      policy: { concurrency: 'queue', timeout_s: 900 },
    },
  }),
  rule({
    id: '6a2d3b0f-2e3c-4d4b-8f90-1b2c3d4e5f60', name: 'Copia de seguridad diaria',
    description: '', enabled: true, trigger_type: 'cron', last_run_at: now - 50_000_000, last_status: 'failed',
    definition: {
      schema: 1, trigger: { type: 'cron', config: { expr: '30 19 * * 1-5' } },
      actions: [{ id: 'a1', plugin: 'files', params: { operation: 'copy', source: 'C:\\Datos\\gestion.db', destination: 'D:\\Backup\\gestion-{{now.ms}}.db', on_conflict: 'rename' } }],
    },
  }),
  rule({
    id: '7b3e4c1a-3f4d-4e5c-9a01-2c3d4e5f6071', name: 'Avisar al ERP con Ctrl+Alt+E',
    description: '', enabled: false, trigger_type: 'hotkey', last_run_at: null, last_status: null,
    definition: {
      schema: 1, trigger: { type: 'hotkey', config: { accelerator: 'ctrl+alt+e' } },
      actions: [{ id: 'a1', plugin: 'http_request', params: { method: 'POST', url: 'https://erp.local/api/ping', bearer_token: 'secret://http/erp' } }],
    },
  }),
];

let settings: Settings = {
  ui_theme: 'office', ui_language: 'es', engine_max_concurrency: 8, logs_retention_days: 30, app_autostart: true,
};

let license: LicenseStatus = {
  mode: 'trial', plan: 'trial', limits: { max_rules: 10, max_plugins: 7, max_executions_per_day: 500 },
  customer: null, expires_at_ms: now + 9 * 86_400_000, trial_days_left: 9, grace_remaining_s: null,
  reason: null, can_execute: true, read_only: false,
};

const logs: LogEvent[] = [
  { ts: now - 1_800_400, level: 20, source: 'scheduler', rule_id: rules[0]!.id, execution_id: 41, message: 'archivo detectado: FAC-2026-0312.png' },
  { ts: now - 1_800_000, level: 20, source: 'plugin:ocr', rule_id: rules[0]!.id, execution_id: 41, message: 'texto extraído (1.284 caracteres)' },
  { ts: now - 1_799_000, level: 20, source: 'engine', rule_id: rules[0]!.id, execution_id: 41, message: 'regla «Facturas escaneadas → OCR → contabilidad» completada' },
  { ts: now - 900_000, level: 30, source: 'engine', rule_id: rules[1]!.id, execution_id: 42, message: 'paso a1: reintento 1/2 en 5 s' },
  { ts: now - 895_000, level: 40, source: 'plugin:files', rule_id: rules[1]!.id, execution_id: 42, message: 'D:\\Backup no existe (¿disco externo desconectado?)' },
  { ts: now - 60_000, level: 20, source: 'license', rule_id: null, execution_id: null, message: 'modo prueba: quedan 9 días' },
];

const fail = (code: string, message: string, errors?: string[], extra?: Record<string, unknown>): never => {
  const e: AppError = { code, message, ...(errors || extra ? { details: { ...(errors ? { errors } : {}), ...extra } } : {}) };
  throw e;
};

const listeners = new Map<string, Set<(p: unknown) => void>>();
export function mockListen(event: string, h: (p: unknown) => void): () => void {
  if (!listeners.has(event)) listeners.set(event, new Set());
  listeners.get(event)!.add(h);
  return () => listeners.get(event)?.delete(h);
}
function emit(event: string, payload: unknown) {
  listeners.get(event)?.forEach((h) => h(payload));
}
let execSeq = 43;

// ── historial simulado: 60 ejecuciones en los últimos 3 días ──
const executions: ExecutionDetail[] = [];
{
  const pattern: ExecStatus[] = ['success', 'success', 'success', 'skipped', 'success', 'failed', 'success', 'timeout'];
  for (let i = 0; i < 60; i++) {
    const r = rules[i % rules.length]!;
    const status = pattern[i % pattern.length]!;
    const started = now - (60 - i) * 4_200_000;
    const dur = status === 'skipped' ? 4 : status === 'timeout' ? 120_000 : 800 + ((i * 7919) % 14_000);
    const steps: StepRecord[] = status === 'skipped' ? [] : r.definition.actions.map((a, idx) => {
      const last = idx === r.definition.actions.length - 1;
      const st: StepRecord['status'] = last && status === 'failed' ? 'failed' : last && status === 'timeout' ? 'timeout' : 'success';
      return {
        id: i * 10 + idx, step_key: a.id, step_index: idx, plugin_id: a.plugin, attempt: 1, status: st,
        error_code: st === 'failed' ? 'FS_NOT_FOUND' : st === 'timeout' ? 'STEP_TIMEOUT' : null,
        error_message: st === 'failed' ? 'D:\\Backup no existe (¿disco externo desconectado?)' : st === 'timeout' ? 'tiempo agotado (120 s)' : null,
        output: st === 'success' ? (a.plugin === 'ocr' ? { text: 'FACTURA Nº 2026-0312\nTotal: 1.284,50 €', chars: 37 } : { ok: true }) : null,
        started_at: started + idx * 300, finished_at: started + dur,
      };
    });
    executions.push({
      id: i + 1, rule_id: r.id, rule_name: r.name, rule_revision: r.revision, trigger_type: r.trigger_type,
      trigger_payload: r.trigger_type === 'file_watch'
        ? { file: { path: `C:\\Compartido\\Facturas\\FAC-2026-${String(300 + i).padStart(4, '0')}.png`, name: `FAC-2026-${String(300 + i).padStart(4, '0')}.png` } }
        : {},
      status, skip_reason: status === 'skipped' ? 'CONDITIONS_FALSE' : null,
      error_code: steps.find((s) => s.status !== 'success')?.error_code ?? (status === 'timeout' ? 'STEP_TIMEOUT' : null),
      error_message: steps.find((s) => s.status !== 'success')?.error_message ?? null,
      queued_at: started - 3, started_at: started, finished_at: started + dur, duration_ms: dur, steps,
    });
  }
}
const usage = () => ({
  rules: rules.length,
  plugins: new Set(rules.filter((r) => r.enabled).flatMap((r) => r.definition.actions.map((a) => a.plugin))).size,
  executions_today: executions.filter((e) => e.started_at! > now - 86_400_000).length,
});

export async function mockInvoke<T>(cmd: string, a: Record<string, unknown> = {}): Promise<T> {
  await new Promise((r) => setTimeout(r, 60));
  const summary = ({ definition: _d, ...r }: Rule) => r;
  const find = (id: unknown) => rules.find((r) => r.id === id) ?? fail('NOT_FOUND', 'regla no encontrada');
  const res = ((): unknown => {
    switch (cmd) {
      case 'get_engine_status': return { state: 'running' };
      case 'list_rules': return { rules: rules.map(summary) };
      case 'get_rule': return structuredClone(find(a.id));
      case 'save_rule': {
        const args = a.args as { id: string | null; name: string; description: string; definition: Rule['definition'] };
        if (!args.definition.actions.length) fail('VALIDATION', 'la regla no es válida', ['actions: debe tener al menos una acción']);
        if (args.id) {
          const r = find(args.id);
          Object.assign(r, { name: args.name, description: args.description, definition: args.definition,
            trigger_type: args.definition.trigger.type, revision: r.revision + 1, updated_at: Date.now() });
          return structuredClone(r);
        }
        const r = rule({ id: uuid(), name: args.name, description: args.description, enabled: false,
          trigger_type: args.definition.trigger.type, last_run_at: null, last_status: null, definition: args.definition });
        rules.push(r);
        return structuredClone(r);
      }
      case 'delete_rule': {
        if (!confirm('¿Eliminar la regla? (en la app real es un diálogo nativo de Windows)')) fail('CANCELLED', 'cancelado');
        rules.splice(rules.indexOf(find(a.id)), 1);
        return { deleted: true };
      }
      case 'set_rule_enabled': { const r = find(a.id); r.enabled = Boolean(a.enabled); return structuredClone(r); }
      case 'run_rule_now': {
        const r = find(a.id); const id = execSeq++;
        setTimeout(() => emit('engine://execution', { execution_id: id, rule_id: r.id, status: 'running', code: null, ts: Date.now() }), 200);
        setTimeout(() => {
          emit('engine://log', { events: [{ ts: Date.now(), level: 20, source: 'engine', rule_id: r.id, execution_id: id, message: `regla «${r.name}» completada` }] });
          emit('engine://execution', { execution_id: id, rule_id: r.id, status: 'success', code: null, ts: Date.now() });
          r.last_status = 'success'; r.last_run_at = Date.now();
        }, 1200);
        return { execution_id: id };
      }
      case 'set_paused': return null;
      case 'restart_engine': return null;
      case 'list_executions': {
        const q = (a.args ?? {}) as { ruleId?: string; status?: string; beforeId?: number; limit?: number };
        return { executions: executions
          .filter((e) => (!q.ruleId || e.rule_id === q.ruleId) && (!q.status || e.status === q.status)
            && (!q.beforeId || e.id < q.beforeId))
          .sort((x, y) => y.id - x.id).slice(0, q.limit ?? 100)
          .map(({ steps: _s, ...e }) => e) };
      }
      case 'get_execution': return structuredClone(executions.find((e) => e.id === a.id) ?? fail('NOT_FOUND', 'ejecución no encontrada'));
      case 'get_machine_code': return { machine_code: 'eyJ2IjoxLCJtaWQiOnsiZ3VpZCI6IjNmOWEyYzFkOGU3YjQ2NTAiLCJjcHUiOiI3YzFlOWQ0YjJhNmYwMzhlIn19' };
      case 'activate_license': {
        const tok = String(a.token ?? '');
        if (tok.split('.').length !== 3) fail('VALIDATION', 'clave de licencia con formato inválido');
        if (tok.includes('otro')) fail('VALIDATION', 'la licencia corresponde a otro equipo');
        license = { ...license, mode: 'licensed', plan: 'pro', customer: 'Gestoría López SL', trial_days_left: null,
          expires_at_ms: now + 365 * 86_400_000, limits: { max_rules: 200, max_plugins: 0, max_executions_per_day: 20_000 } };
        setTimeout(() => emit('engine://license', { ...license, usage: usage() }), 50);
        return { ...license, usage: usage() };
      }
      case 'set_secret': {
        const s = a.args as { reference: string; kind: SecretRefInfo['kind']; label: string; value: string };
        const prev = secrets.find((x) => x.ref === s.reference);
        secrets = [...secrets.filter((x) => x.ref !== s.reference),
          { ref: s.reference, kind: s.kind, label: s.label, backend: 'wincred', used_by: prev?.used_by ?? 0, last_used_at: prev?.last_used_at ?? null }]
          .sort((x, y) => x.ref.localeCompare(y.ref));
        return { ref: s.reference };
      }
      case 'delete_secret': {
        const ref = String(a.reference);
        const s = secrets.find((x) => x.ref === ref) ?? fail('NOT_FOUND', 'secreto no encontrado');
        if (!confirm(`¿Eliminar ${ref}? (en la app real es un diálogo nativo de Windows)`)) fail('CANCELLED', 'cancelado');
        if (s.used_by > 0) fail('VALIDATION', 'el secreto está en uso', undefined, { rule_ids: rules.filter((r) => JSON.stringify(r.definition).includes(ref)).map((r) => r.id) });
        secrets = secrets.filter((x) => x.ref !== ref);
        return { deleted: true };
      }
      case 'query_logs': return { logs: [...logs].reverse() };
      case 'list_plugins': return { plugins };
      case 'get_settings': return { settings };
      case 'set_setting': settings = { ...settings, [a.key as string]: a.value }; return { settings };
      case 'get_license_status': return { ...license, usage: usage() };
      case 'list_secret_refs': return { secrets };
      case 'pick_path': return 'C:\\Compartido\\Facturas';
      default: return fail('ENGINE_ERROR', `comando no simulado: ${cmd}`);
    }
  })();
  return res as T;
}
