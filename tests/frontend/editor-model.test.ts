import { describe, expect, it } from 'vitest';
import {
  addStep, availableVariables, brokenReferences, cleanDefinition, describeCron, fromJson, moveStep, newDefinition, normalizeDefinition,
  nextStepId, parseServerErrors, removeStep, setTrigger, toJson, validate,
} from '../../src/lib/editor/model';
import type { ConditionNode, PluginManifest } from '../../src/lib/api/types';

const ocr: PluginManifest = {
  id: 'ocr', version: '1.0.0', name: { es: 'OCR' }, description: { es: '' }, permissions: [], destructive: false,
  default_timeout_s: 60, max_timeout_s: 600,
  params_schema: { type: 'object', required: ['image_path'], properties: { image_path: { type: 'string' }, lang: { enum: ['spa'], default: 'spa' } } },
  output_schema: { type: 'object', properties: { text: { type: 'string' }, chars: { type: 'integer' } } },
};
const mail: PluginManifest = {
  ...ocr, id: 'email_smtp',
  params_schema: { type: 'object', required: ['to', 'smtp_password'], properties: { to: { type: 'string' }, smtp_password: { type: 'string', 'x-secret': true } } },
  output_schema: {},
};
const M = new Map([[ocr.id, ocr], [mail.id, mail]]);

describe('condiciones: JSON del motor ⇄ grupos de la UI', () => {
  const cases: (ConditionNode | undefined)[] = [
    undefined,
    { field: 'trigger.file.ext', op: 'eq', value: '.pdf' },
    { all: [{ field: 'trigger.file.ext', op: 'eq', value: '.pdf' }, { any: [{ field: 'now.ms', op: 'gt', value: 0 }] }] },
    { not: { any: [{ field: 'trigger.file.name', op: 'exists' }] } },
  ];
  it.each(cases.map((c) => [JSON.stringify(c), c]))('ida y vuelta %s', (_s, c) => {
    const back = toJson(fromJson(c));
    if (c === undefined) expect(back).toBeUndefined();
    else if ('field' in c) expect(back).toEqual({ all: [c] }); // una hoja suelta se envuelve en un grupo
    else expect(back).toEqual(c);
  });
  it('grupo vacío = sin condiciones (siempre)', () => {
    expect(toJson({ kind: 'group', mode: 'all', negate: false, items: [{ kind: 'group', mode: 'any', negate: false, items: [] }] })).toBeUndefined();
  });
  it('los operadores unarios no envían value', () => {
    const g = fromJson({ all: [{ field: 'trigger.file.name', op: 'exists', value: 'x' }] });
    expect(toJson(g)).toEqual({ all: [{ field: 'trigger.file.name', op: 'exists' }] });
  });
});

describe('pasos', () => {
  it('ids estables y reutiliza huecos', () => {
    const d = newDefinition('file_watch');
    addStep(d, ocr); addStep(d, mail);
    expect(d.actions.map((a) => a.id)).toEqual(['a1', 'a2']);
    removeStep(d, 0);
    expect(nextStepId(d.actions)).toBe('a1');
  });
  it('valores por defecto del esquema', () => {
    const d = newDefinition();
    expect(addStep(d, ocr).params).toEqual({ image_path: '', lang: 'spa' });
    expect(addStep(d, mail).params).toEqual({ to: '' }); // el secreto NO se rellena
  });
  it('mover respeta los límites', () => {
    const d = newDefinition(); addStep(d, ocr); addStep(d, mail);
    expect(moveStep(d, 0, -1)).toBe(false);
    expect(moveStep(d, 0, 1)).toBe(true);
    expect(d.actions[0]!.plugin).toBe('email_smtp');
  });
});

describe('variables y referencias', () => {
  it('un paso solo ve las salidas de los anteriores', () => {
    const d = newDefinition('file_watch'); addStep(d, ocr); addStep(d, mail);
    const v0 = availableVariables(d, 0, M).map((v) => v.path);
    const v1 = availableVariables(d, 1, M).map((v) => v.path);
    expect(v0).toContain('trigger.file.path');
    expect(v0).not.toContain('steps.a1.output.text');
    expect(v1).toContain('steps.a1.output.text');
  });
  it('detecta referencias rotas al reordenar', () => {
    const d = newDefinition('file_watch'); addStep(d, ocr); addStep(d, mail);
    d.actions[1]!.params.to = '{{steps.a1.output.text}}';
    expect(brokenReferences(d, M).size).toBe(0);
    moveStep(d, 1, -1);
    expect(brokenReferences(d, M).get('a2')).toEqual(['steps.a1.output.text']);
  });
  it('cambiar de disparador invalida variables del anterior', () => {
    const d = newDefinition('file_watch'); addStep(d, ocr);
    d.actions[0]!.params.image_path = '{{trigger.file.path}}';
    setTrigger(d, 'cron');
    expect(brokenReferences(d, M).get('a1')).toEqual(['trigger.file.path']);
  });
});

describe('validación', () => {
  it('rutas de error con el mismo formato que el motor', () => {
    const d = newDefinition('file_watch'); addStep(d, mail);
    d.actions[0]!.params.smtp_password = 'contraseña-en-claro';
    const e = validate('', d, M);
    expect(e.get('name')).toBe('editor.err.name_required');
    expect(e.get('trigger/path')).toBe('editor.err.required');
    expect(e.get('actions/a1/to')).toBe('editor.err.required');
    expect(e.get('actions/a1/smtp_password')).toBe('editor.err.secret_plain');
  });
  it('variables {{…}} prohibidas en campos peligrosos (igual que el motor)', () => {
    const sql: PluginManifest = { ...mail, id: 'sqlite_query', params_schema: { type: 'object', required: [], properties: {
      sql: { type: 'string', 'x-no-template': true }, url: { type: 'string', 'x-template': 'path-only' } } } };
    const MM = new Map([[sql.id, sql]]);
    const d = newDefinition('manual'); addStep(d, sql);
    d.actions[0]!.params = { sql: "DELETE FROM t WHERE n='{{trigger.x}}'", url: 'https://{{trigger.x}}.com/a' };
    let e = validate('x', d, MM);
    expect(e.get('actions/a1/sql')).toBe('editor.err.no_template');
    expect(e.get('actions/a1/url')).toBe('editor.err.template_host');
    d.actions[0]!.params = { sql: 'SELECT 1 WHERE n = ?', url: 'https://api.example.com/a/{{trigger.x}}' };
    e = validate('x', d, MM);
    expect(e.has('actions/a1/sql') || e.has('actions/a1/url')).toBe(false);
  });
  it('sin acciones', () => {
    expect(validate('x', newDefinition('manual'), M).get('actions')).toBe('editor.err.no_actions');
  });
  it('errores del motor → mapa por campo', () => {
    const m = parseServerErrors(['actions/a1/url: \'x\' does not match \'^https?://\'', 'trigger: expresión cron inválida']);
    expect(m.get('actions/a1/url')).toContain('does not match');
    expect(m.get('trigger')).toBe('expresión cron inválida');
  });
  it('cleanDefinition quita nulos de inputs numéricos vacíos', () => {
    const d = newDefinition(); addStep(d, ocr);
    Object.assign(d.actions[0]!, { timeout_s: null, retries: undefined, continue_on_error: false });
    d.actions[0]!.params.lang = null;
    const c = cleanDefinition(d);
    expect(c.actions[0]).toEqual({ id: 'a1', plugin: 'ocr', params: { image_path: '' } });
  });
});

describe('cron legible', () => {
  it.each([
    ['0 9 * * 1-5', 'De lunes a viernes a las 09:00'],
    ['30 19 * * *', 'Todos los días a las 19:30'],
    ['*/15 * * * *', 'Cada 15 minutos'],
    ['0 9 1 * *', 'El día 1 de cada mes a las 09:00'],
    ['0 10 * * 1', 'Cada lunes a las 10:00'],
    ['0 9 * 1 *', null],
    ['basura', null],
  ])('%s', (expr, out) => expect(describeCron(expr)).toBe(out));
});

describe('normalizeDefinition', () => {
  it('regla sin policy (válida para el motor) recibe los valores por defecto del motor', () => {
    const d = normalizeDefinition({ schema: 1, trigger: { type: 'manual', config: {} }, actions: [] });
    expect(d.policy).toEqual({ concurrency: 'skip', timeout_s: 900 });
  });
  it('respeta la policy existente', () => {
    const d = normalizeDefinition({ schema: 1, trigger: { type: 'manual', config: {} }, actions: [],
      policy: { concurrency: 'queue', timeout_s: 60 } });
    expect(d.policy).toEqual({ concurrency: 'queue', timeout_s: 60 });
  });
});
