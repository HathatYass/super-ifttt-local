// Estado global de la aplicación (runes en módulo .svelte.ts).
import { ipc } from '../api/ipc';
import { events } from '../api/events';
import type {
  EngineStatus, LicenseStatus, LogEvent, PluginInfo, PluginManifest, RuleSummary, SecretRefInfo,
} from '../api/types';
import { syncThemeFromSettings } from './theme.svelte';
import { setLanguage } from '../i18n/index.svelte';

const LOG_BUFFER = 5000;

export type View = 'rules' | 'history' | 'secrets' | 'license' | 'settings';

export const app = $state({
  engine: { state: 'starting' } as EngineStatus,
  license: null as LicenseStatus | null,
  rules: [] as RuleSummary[],
  plugins: [] as PluginInfo[],
  secrets: [] as SecretRefInfo[],
  logs: [] as LogEvent[],
  selectedId: null as string | null, // 'new' = regla nueva
  running: {} as Record<string, number>, // rule_id → execution_id en curso
  view: 'rules' as View,
  historyRuleId: null as string | null, // filtro inicial del Historial («Ver historial» desde el editor)
  /** Contador que sube con cada execution.update terminado: el Historial se refresca al cambiar. */
  executionTick: 0,
});

export function go(view: View, opts: { ruleId?: string | null } = {}) {
  if (view === 'history') app.historyRuleId = opts.ruleId ?? null;
  app.view = view;
}

export async function refreshLicense() {
  app.license = await ipc.licenseStatus();
}

export async function refreshSecrets() {
  app.secrets = await ipc.listSecretRefs();
}

export const manifests = (): Map<string, PluginManifest> =>
  new Map(app.plugins.map((p) => [p.id, p.manifest]));

export async function refreshRules() {
  app.rules = await ipc.listRules();
  // guardar/activar/borrar cambia el consumo frente a los límites del plan
  void refreshLicense().catch(() => undefined);
}

function pushLogs(evts: LogEvent[]) {
  const next = app.logs.concat(evts);
  app.logs = next.length > LOG_BUFFER ? next.slice(next.length - LOG_BUFFER) : next;
}

/** Carga inicial + suscripción a eventos. Devuelve la función de limpieza. */
export async function bootstrap(): Promise<() => void> {
  const unsubs = await Promise.all([
    events.engineStatus((s) => (app.engine = s)),
    events.engineReady(() => void loadAll()),
    events.logBatch(({ events: evts }) => pushLogs(evts)),
    events.license((l) => (app.license = l)),
    events.execution((u) => {
      if (u.status === 'running') app.running[u.rule_id] = u.execution_id;
      else if (u.status !== 'queued') {
        delete app.running[u.rule_id];
        const r = app.rules.find((x) => x.id === u.rule_id);
        if (r) { r.last_status = u.status; r.last_run_at = u.ts; }
        app.executionTick++;
      }
    }),
  ]);
  app.engine = await ipc.engineStatus();
  if (app.engine.state === 'running') await loadAll();
  return () => unsubs.forEach((u) => u());
}

async function loadAll() {
  const [settings, license, rules, plugins, secrets, logs] = await Promise.all([
    ipc.getSettings(), ipc.licenseStatus(), ipc.listRules(), ipc.listPlugins(), ipc.listSecretRefs(),
    ipc.queryLogs({ limit: 500 }),
  ]);
  syncThemeFromSettings(settings.ui_theme);
  setLanguage(settings.ui_language);
  Object.assign(app, { license, rules, plugins, secrets, logs: logs.reverse() });
}
