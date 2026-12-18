<script lang="ts">
  import type { ActionStep, PluginManifest, SecretRefInfo } from '../../api/types';
  import type { FieldErrors, Variable } from '../../editor/model';
  import { i18n, t } from '../../i18n/index.svelte';
  import SchemaForm from './SchemaForm.svelte';

  let { step, index, count, manifest, vars, secrets, errors, onmove, onremove }: {
    step: ActionStep; index: number; count: number; manifest: PluginManifest | undefined;
    vars: Variable[]; secrets: SecretRefInfo[]; errors: FieldErrors;
    onmove: (delta: -1 | 1) => void; onremove: () => void;
  } = $props();

  const name = $derived(manifest ? (manifest.name[i18n.lang] ?? manifest.name.es) : step.plugin);
  const stepErr = $derived(errors.get(`actions/${step.id}`));
</script>

<article class="step" class:invalid={!!stepErr}>
  <header>
    <span class="num mono">{index + 1}</span>
    <div class="title-wrap">
      <span class="name">{name}</span>
      <span class="chip">{step.id}</span>
      {#if manifest?.destructive}<span class="chip warn" title={t('editor.destructive')}>⚠ {t('editor.destructive')}</span>{/if}
    </div>
    <div class="tools">
      <button type="button" class="btn btn-ghost btn-icon btn-sm" aria-label={t('editor.move_up')} disabled={index === 0} onclick={() => onmove(-1)}>↑</button>
      <button type="button" class="btn btn-ghost btn-icon btn-sm" aria-label={t('editor.move_down')} disabled={index === count - 1} onclick={() => onmove(1)}>↓</button>
      <button type="button" class="btn btn-ghost btn-icon btn-sm" aria-label={t('editor.remove')} onclick={onremove}>✕</button>
    </div>
  </header>

  {#if stepErr}<p class="error-text">{stepErr.startsWith('editor.') ? t(stepErr) : stepErr}</p>{/if}

  {#if manifest}
    <SchemaForm schema={manifest.params_schema} params={step.params} {vars} {secrets} {errors}
      errPrefix={`actions/${step.id}`} idPrefix={`p-${step.id}`} />

    <details class="adv">
      <summary class="small muted">{t('editor.advanced')}</summary>
      <div class="adv-grid">
        <div class="field"><label for="to-{step.id}">{t('editor.timeout')}</label>
          <input id="to-{step.id}" class="input" type="number" min="1" max={manifest.max_timeout_s}
            placeholder={String(manifest.default_timeout_s)} bind:value={step.timeout_s} /></div>
        <div class="field"><label for="re-{step.id}">{t('editor.retries')}</label>
          <input id="re-{step.id}" class="input" type="number" min="0" max="5" placeholder="0" bind:value={step.retries} /></div>
        <div class="field"><label for="bo-{step.id}">{t('editor.backoff')}</label>
          <input id="bo-{step.id}" class="input" type="number" min="1" max="300" placeholder="5" bind:value={step.retry_backoff_s} /></div>
        <label class="check"><input type="checkbox" bind:checked={step.continue_on_error} />{t('editor.continue_on_error')}</label>
      </div>
    </details>
  {/if}
</article>

<style>
  .step {
    display: flex; flex-direction: column; gap: var(--space-3); padding: var(--space-4);
    background: var(--bg-primary); border: var(--border-width) solid var(--border); border-radius: var(--radius);
  }
  .step.invalid { border-color: var(--danger); }
  header { display: flex; align-items: center; gap: var(--space-3); }
  .num {
    display: inline-grid; place-items: center; width: 24px; height: 24px; flex: none; font-weight: 600;
    background: var(--block-then); color: var(--bg-elevated); border-radius: var(--radius-sm);
  }
  .title-wrap { flex: 1; display: flex; align-items: center; gap: var(--space-2); min-width: 0; }
  .name { font-weight: 600; }
  .warn { border-color: var(--danger); color: var(--danger); }
  .tools { display: flex; gap: var(--space-1); }
  .adv summary { cursor: pointer; }
  .adv-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--space-3); margin-top: var(--space-3); align-items: end; }
</style>
