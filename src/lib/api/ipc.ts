// Una función por comando de la lista blanca (src-tauri/build.rs).
// Con `vite --mode mock` se usa mock.ts y la UI funciona en un navegador normal.
import { invoke } from '@tauri-apps/api/core';
import { mockInvoke } from './mock';
import type {
  EngineStatus, ExecStatus, ExecutionDetail, ExecutionSummary, LicenseStatus, LogEvent, PluginInfo, Rule,
  RuleDefinition, RuleSummary, SecretRefInfo, Settings,
} from './types';

declare const __MOCK_IPC__: boolean;

function call<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  return __MOCK_IPC__ ? mockInvoke<T>(cmd, args) : invoke<T>(cmd, args);
}

export interface SaveRuleArgs {
  id: string | null;
  name: string;
  description: string;
  definition: RuleDefinition;
  expectedRevision: number | null;
}

export interface LogQuery {
  sinceMs?: number;
  untilMs?: number;
  minLevel?: 'debug' | 'info' | 'warning' | 'error' | 'critical';
  ruleId?: string;
  executionId?: number;
  text?: string;
  limit?: number;
}

export interface ExecutionQuery {
  ruleId?: string;
  status?: ExecStatus;
  beforeId?: number;
  limit?: number;
}

export const ipc = {
  engineStatus: () => call<EngineStatus>('get_engine_status'),
  restartEngine: () => call<void>('restart_engine'),
  setPaused: (paused: boolean) => call<void>('set_paused', { paused }),

  listRules: () => call<{ rules: RuleSummary[] }>('list_rules').then((r) => r.rules),
  getRule: (id: string) => call<Rule>('get_rule', { id }),
  saveRule: (args: SaveRuleArgs) => call<Rule>('save_rule', { args }),
  /** Muestra un diálogo nativo de confirmación (Rust). Rechaza con code=CANCELLED. */
  deleteRule: (id: string) => call<{ deleted: boolean }>('delete_rule', { id }),
  setRuleEnabled: (id: string, enabled: boolean) => call<Rule>('set_rule_enabled', { id, enabled }),
  runRuleNow: (id: string) => call<{ execution_id: number | null }>('run_rule_now', { id }),

  listExecutions: (args: ExecutionQuery = {}) =>
    call<{ executions: ExecutionSummary[] }>('list_executions', { args }).then((r) => r.executions),
  getExecution: (id: number) => call<ExecutionDetail>('get_execution', { id }),

  queryLogs: (args: LogQuery) => call<{ logs: LogEvent[] }>('query_logs', { args }).then((r) => r.logs),
  listPlugins: () => call<{ plugins: PluginInfo[] }>('list_plugins').then((r) => r.plugins),

  getSettings: () => call<{ settings: Settings }>('get_settings').then((r) => r.settings),
  setSetting: <K extends keyof Settings>(key: K, value: Settings[K]) =>
    call<{ settings: Settings }>('set_setting', { key, value }),

  licenseStatus: () => call<LicenseStatus>('get_license_status'),
  activateLicense: (token: string) => call<LicenseStatus>('activate_license', { token }),
  machineCode: () => call<{ machine_code: string }>('get_machine_code'),

  listSecretRefs: () => call<{ secrets: SecretRefInfo[] }>('list_secret_refs').then((r) => r.secrets),
  setSecret: (args: { reference: string; kind: string; label: string; value: string }) =>
    call<{ ref: string }>('set_secret', { args }),
  deleteSecret: (reference: string) => call<{ deleted: boolean }>('delete_secret', { reference }),

  pickPath: (args: { kind: 'file' | 'folder'; title?: string; filters?: { name: string; extensions: string[] }[] }) =>
    call<string | null>('pick_path', { args }),
};
