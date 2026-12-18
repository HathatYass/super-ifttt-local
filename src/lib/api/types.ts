// Espejo de los contratos del motor (rule_engine.py, plugin_base.py, db/__init__.py).

export type TriggerType = 'cron' | 'interval' | 'file_watch' | 'hotkey' | 'startup' | 'manual';

export type Op =
  | 'eq' | 'ne' | 'gt' | 'gte' | 'lt' | 'lte'
  | 'contains' | 'not_contains' | 'starts_with' | 'ends_with'
  | 'matches' | 'in' | 'exists' | 'is_empty';

export interface ConditionLeaf {
  field: string;
  op: Op;
  value?: unknown;
}
export type ConditionNode =
  | { all: ConditionNode[] }
  | { any: ConditionNode[] }
  | { not: ConditionNode }
  | ConditionLeaf;

export interface ActionStep {
  id: string;
  plugin: string;
  params: Record<string, unknown>;
  timeout_s?: number;
  retries?: number;
  retry_backoff_s?: number;
  continue_on_error?: boolean;
}

export interface RulePolicy {
  concurrency?: 'skip' | 'queue' | 'parallel';
  max_parallel?: number;
  timeout_s?: number;
}

export interface RuleDefinition {
  schema: 1;
  trigger: { type: TriggerType; config: Record<string, unknown> };
  conditions?: ConditionNode;
  actions: ActionStep[];
  policy?: RulePolicy;
}

export type ExecStatus = 'queued' | 'running' | 'success' | 'failed' | 'timeout' | 'skipped' | 'cancelled';

export interface RuleSummary {
  id: string;
  name: string;
  description: string;
  enabled: boolean;
  trigger_type: TriggerType;
  revision: number;
  created_at: number;
  updated_at: number;
  last_run_at: number | null;
  last_status: ExecStatus | null;
}
export interface Rule extends RuleSummary {
  definition: RuleDefinition;
}

export interface JsonSchema {
  type?: string;
  title?: string;
  enum?: unknown[];
  default?: unknown;
  minimum?: number;
  maximum?: number;
  maxLength?: number;
  pattern?: string;
  required?: string[];
  properties?: Record<string, JsonSchema>;
  additionalProperties?: boolean | JsonSchema;
  items?: JsonSchema;
  'x-secret'?: boolean;
  'x-multiline'?: boolean;
  'x-widget'?: 'file' | 'folder';
  'x-enum-labels'?: Record<string, string>;
  /** El motor rechaza variables {{…}} en este campo (SQL, ruta del script, servidor SMTP). */
  'x-no-template'?: boolean;
  /** 'path-only': variables solo después del dominio (URL). */
  'x-template'?: 'path-only';
}

export interface PluginManifest {
  id: string;
  version: string;
  name: Record<string, string>;
  description: Record<string, string>;
  permissions: string[];
  params_schema: JsonSchema;
  output_schema: JsonSchema;
  default_timeout_s: number;
  max_timeout_s: number;
  destructive: boolean;
}
export interface PluginInfo {
  id: string;
  version: string;
  source: 'builtin' | 'external';
  enabled: boolean;
  manifest: PluginManifest;
}

export interface SecretRefInfo {
  ref: string;
  kind: 'smtp' | 'http' | 'sqlite' | 'generic';
  label: string;
  backend: string;
  used_by: number;
  last_used_at: number | null;
}

export type LogLevel = 10 | 20 | 30 | 40 | 50;
export interface LogEvent {
  ts: number;
  level: LogLevel;
  source: string;
  rule_id: string | null;
  execution_id: number | null;
  message: string;
  data?: unknown;
}

export interface ExecutionUpdate {
  execution_id: number;
  rule_id: string;
  status: ExecStatus;
  code: string | null;
  ts: number;
}

export type EngineStatus =
  | { state: 'starting' }
  | { state: 'running' }
  | { state: 'restarting'; attempt: number }
  | { state: 'failed'; reason: string }
  | { state: 'stopped' };

export interface LicenseStatus {
  mode: 'trial' | 'licensed' | 'grace_readonly' | 'locked' | 'expired' | 'invalid';
  plan: string;
  limits: { max_rules: number; max_plugins: number; max_executions_per_day: number };
  customer: string | null;
  expires_at_ms: number | null;
  trial_days_left: number | null;
  grace_remaining_s: number | null;
  reason: string | null;
  can_execute: boolean;
  read_only: boolean;
  /** Consumo frente a los límites (license.status; ausente en engine.ready). */
  usage?: LicenseUsage;
}
export interface LicenseUsage {
  rules: number;
  plugins: number;
  executions_today: number;
}

export interface ExecutionSummary {
  id: number;
  rule_id: string;
  rule_name?: string;
  rule_revision: number;
  trigger_type: TriggerType;
  trigger_payload: Record<string, unknown>;
  status: ExecStatus;
  skip_reason: string | null;
  error_code: string | null;
  error_message: string | null;
  queued_at: number;
  started_at: number | null;
  finished_at: number | null;
  duration_ms: number | null;
}
export interface StepRecord {
  id: number;
  step_key: string;
  step_index: number;
  plugin_id: string;
  attempt: number;
  status: 'running' | 'success' | 'failed' | 'timeout' | 'cancelled';
  error_code: string | null;
  error_message: string | null;
  output: Record<string, unknown> | null;
  started_at: number;
  finished_at: number | null;
}
export interface ExecutionDetail extends ExecutionSummary {
  steps: StepRecord[];
}

export type Theme = 'office' | 'hacker';
export type Language = 'es' | 'en';

export interface Settings {
  ui_theme: Theme;
  ui_language: Language;
  engine_max_concurrency: number;
  logs_retention_days: number;
  app_autostart: boolean;
}

/** Error IPC normalizado (commands.rs::AppError). */
export interface AppError {
  code: string;
  message: string;
  details?: { errors?: string[]; [k: string]: unknown };
}

export function isAppError(e: unknown): e is AppError {
  return typeof e === 'object' && e !== null && 'code' in e && 'message' in e;
}
