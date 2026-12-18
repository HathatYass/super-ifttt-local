<script lang="ts">
  import { untrack } from 'svelte';
  import { ipc } from '../../api/ipc';
  import { isAppError, type Rule, type RuleDefinition } from '../../api/types';
  import { app, manifests, refreshRules } from '../../stores/app.svelte';
  import { t } from '../../i18n/index.svelte';
  import {
    availableVariables, cleanDefinition, emptyGroup, fromJson, newDefinition, normalizeDefinition, parseServerErrors, toJson, validate,
    type CondGroup, type FieldErrors,
  } from '../../editor/model';
  import Toggle from '../ui/Toggle.svelte';
  import WhenBlock from './WhenBlock.svelte';
  import IfBlock from './IfBlock.svelte';
  import ThenBlock from './ThenBlock.svelte';

  let { ruleId }: { ruleId: string } = $props();

  let base = $state<Rule | null>(null);
  let draft = $state({ name: '', description: '', def: newDefinition() as RuleDefinition });
  let group = $state<CondGroup>(emptyGroup());
  let baseline = $state('');
  let touched = $state(false);
  let saving = $state(false);
  let serverErrors = $state<FieldErrors>(new Map());
  let banner = $state<{ kind: 'ok' | 'error'; text: string } | null>(null);

  const mf = $derived(manifests());
  const snapshot = () => JSON.stringify([draft.name, draft.description, cleanDefinition({ ...draft.def, conditions: toJson(group) })]);
  const dirty = $derived(snapshot() !== baseline);
  const clientErrors = $derived(validate(draft.name, draft.def, mf));
  const errors = $derived<FieldErrors>(touched ? new Map([...clientErrors, ...serverErrors]) : serverErrors);
  const condVars = $derived(availableVariables(draft.def, 0, mf)); // condiciones: solo trigger.* y now.*
  const readOnly = $derived(app.license?.read_only ?? false);

  function loadFrom(r: Rule | null) {
    base = r;
    draft.name = r?.name ?? '';
    draft.description = r?.description ?? '';
    draft.def = r ? normalizeDefinition($state.snapshot(r.definition) as RuleDefinition) : newDefinition('file_watch');
    group = fromJson(draft.def.conditions);
    baseline = snapshot();
    touched = false;
    serverErrors = new Map();
  }

  // Solo depende de ruleId: loadFrom lee el borrador y, sin untrack, cada
  // pulsación de tecla volvería a disparar la carga y borraría lo escrito.
  $effect(() => {
    const id = ruleId;
    untrack(() => {
      if (id === 'new') loadFrom(null);
      else void ipc.getRule(id).then(loadFrom);
    });
  });

  async function save() {
    touched = true;
    serverErrors = new Map();
    banner = null;
    if (clientErrors.size) return;
    saving = true;
    try {
      const definition = cleanDefinition({ ...$state.snapshot(draft.def), conditions: toJson($state.snapshot(group)) });
      const saved = await ipc.saveRule({
        id: base?.id ?? null, name: draft.name.trim(), description: draft.description,
        definition, expectedRevision: base?.revision ?? null,
      });
      loadFrom(saved);
      app.selectedId = saved.id;
      await refreshRules();
      banner = { kind: 'ok', text: t('editor.saved') };
    } catch (e) {
      if (isAppError(e)) {
        serverErrors = parseServerErrors(e.details?.errors);
        banner = { kind: 'error', text: `${t('editor.err.server')}: ${e.message}` };
      } else throw e;
    } finally {
      saving = false;
    }
  }

  async function remove() {
    if (!base) return;
    try {
      await ipc.deleteRule(base.id);
      app.selectedId = null;
      await refreshRules();
    } catch (e) {
      if (!(isAppError(e) && e.code === 'CANCELLED')) throw e;
    }
  }

  async function setEnabled(v: boolean) {
    if (!base) return;
    base = await ipc.setRuleEnabled(base.id, v);
    await refreshRules();
  }

  function onkeydown(e: KeyboardEvent) {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); void save(); }
  }
</script>

<svelte:window {onkeydown} />

<div class="editor">
  <header class="head">
    <div class="ident">
      <input class="name-input" aria-label={t('editor.name')} placeholder={t('editor.name')}
        class:invalid={errors.has('name')} bind:value={draft.name} disabled={readOnly} />
      <input class="input desc" aria-label={t('editor.description')} placeholder={t('editor.description')}
        bind:value={draft.description} disabled={readOnly} />
    </div>
    <div class="tools">
      {#if base}
        <span class="chip">{t('editor.revision', { n: base.revision })}</span>
        <label class="check"><Toggle checked={base.enabled} label={t('editor.enabled')} onchange={setEnabled}
          disabled={readOnly || dirty} />{t('editor.enabled')}</label>
      {/if}
      {#if dirty}<span class="chip unsaved">● {t('editor.unsaved')}</span>{/if}
      {#if base}
        <button class="btn" disabled={dirty || !!app.running[base.id]} onclick={() => ipc.runRuleNow(base!.id)}>▶ {t('editor.run_now')}</button>
        <button class="btn btn-danger" disabled={readOnly} onclick={remove}>{t('editor.delete')}</button>
      {/if}
      {#if dirty && base}<button class="btn btn-ghost" onclick={() => loadFrom(base)}>{t('editor.discard')}</button>{/if}
      <button class="btn btn-primary" disabled={!dirty || saving || readOnly} onclick={save}>
        {saving ? t('editor.saving') : t('editor.save')}
      </button>
    </div>
  </header>

  {#if banner}<p class="banner {banner.kind}" role="status">{banner.text}</p>{/if}
  {#if errors.has('name')}<p class="error-text">{t(errors.get('name')!)}</p>{/if}

  <div class="spine" class:locked={readOnly}>
    <WhenBlock def={draft.def} {errors} />
    <IfBlock {group} vars={condVars} />
    <ThenBlock def={draft.def} manifests={mf} secrets={app.secrets} {errors} />

    <details class="policy panel">
      <summary class="small">{t('editor.advanced')}</summary>
      <div class="policy-grid">
        <div class="field">
          <label for="pol-c">{t('editor.policy')}</label>
          <select id="pol-c" class="select" bind:value={draft.def.policy!.concurrency}>
            <option value="skip">{t('editor.policy.skip')}</option>
            <option value="queue">{t('editor.policy.queue')}</option>
            <option value="parallel">{t('editor.policy.parallel')}</option>
          </select>
        </div>
        <div class="field">
          <label for="pol-t">{t('editor.rule_timeout')}</label>
          <input id="pol-t" class="input" type="number" min="1" max="86400" bind:value={draft.def.policy!.timeout_s} />
        </div>
      </div>
    </details>
  </div>
</div>

<style>
  .editor { display: flex; flex-direction: column; gap: var(--space-4); padding: var(--space-5) var(--space-6) var(--space-6); max-width: 1080px; }
  .head { display: flex; gap: var(--space-4); align-items: flex-start; justify-content: space-between; flex-wrap: wrap; }
  .ident { flex: 1 1 360px; display: flex; flex-direction: column; gap: var(--space-2); min-width: 0; }
  .name-input {
    font: var(--title-weight) var(--text-2xl) / 1.2 var(--font-title); text-transform: var(--title-transform);
    letter-spacing: var(--title-letter-spacing); color: var(--text-primary);
    background: transparent; border: 0; border-bottom: var(--border-width) dashed var(--border); border-radius: 0;
    padding: var(--space-1) 0; width: 100%;
  }
  .name-input:focus { outline: none; border-bottom-color: var(--accent-secondary); box-shadow: none; }
  .name-input.invalid { border-bottom-color: var(--danger); }
  .desc { background: transparent; }
  .tools { display: flex; align-items: center; gap: var(--space-2); flex-wrap: wrap; }
  .unsaved { border-color: var(--warning); color: var(--warning); }
  .banner { margin: 0; padding: var(--space-2) var(--space-3); border-radius: var(--radius); border: var(--border-width) solid; font-size: var(--text-sm); }
  .banner.ok { border-color: var(--success); color: var(--success); }
  .banner.error { border-color: var(--danger); color: var(--danger); }
  /* Espina vertical: une Cuándo → Si → Entonces */
  .spine { position: relative; display: flex; flex-direction: column; gap: var(--space-5); }
  .spine::before {
    content: ''; position: absolute; left: 9px; top: 10px; bottom: 56px;
    border-left: var(--border-width) solid var(--spine);
  }
  .spine.locked { pointer-events: none; opacity: 0.7; }
  .policy { margin-left: var(--space-6); padding: var(--space-3) var(--space-4); }
  .policy summary { cursor: pointer; color: var(--text-secondary); }
  .policy-grid { display: grid; grid-template-columns: 2fr 1fr; gap: var(--space-4); margin-top: var(--space-3); }
</style>
