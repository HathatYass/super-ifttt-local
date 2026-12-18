<script lang="ts">
  import type { RuleDefinition } from '../../api/types';
  import { TRIGGERS, setTrigger, CRON_PRESETS, describeCron, type FieldErrors } from '../../editor/model';
  import { ipc } from '../../api/ipc';
  import { t } from '../../i18n/index.svelte';
  import Block from './Block.svelte';

  // `def` es un proxy $state del editor: se muta en sitio.
  let { def, errors }: { def: RuleDefinition; errors: FieldErrors } = $props();
  const c = $derived(def.trigger.config);
  const err = (k: string) => errors.get(`trigger/${k}`);
  const EVENTS = ['created', 'modified', 'moved', 'deleted'];

  function toggleEvent(ev: string, on: boolean) {
    const cur = new Set((c.events as string[]) ?? []);
    if (on) cur.add(ev); else cur.delete(ev);
    def.trigger.config.events = [...cur];
  }
  async function pickFolder() {
    const p = await ipc.pickPath({ kind: 'folder', title: t('trigger.folder') });
    if (p) def.trigger.config.path = p;
  }
</script>

<Block kind="when" label={t('editor.when')} hint={t('editor.when_hint')} error={errors.get('trigger')}>
  <div class="types" role="radiogroup" aria-label={t('editor.when')}>
    {#each TRIGGERS as m (m.type)}
      <button type="button" role="radio" aria-checked={def.trigger.type === m.type}
        class="type" class:active={def.trigger.type === m.type} onclick={() => setTrigger(def, m.type)}>
        <span class="glyph" aria-hidden="true">{m.glyph}</span>{t(m.label)}
      </button>
    {/each}
  </div>

  {#if def.trigger.type === 'file_watch'}
    <div class="grid">
      <div class="field wide">
        <label for="tw-path">{t('trigger.folder')}</label>
        <div class="row">
          <input id="tw-path" class="input mono" class:invalid={err('path')} bind:value={def.trigger.config.path} placeholder="C:\Compartido\Entrada" />
          <button type="button" class="btn" onclick={pickFolder}>{t('editor.pick')}</button>
        </div>
        {#if err('path')}<span class="error-text">{t(err('path')!)}</span>{/if}
      </div>
      <div class="field">
        <label for="tw-pat">{t('trigger.patterns')}</label>
        <input id="tw-pat" class="input mono" value={((c.patterns as string[]) ?? []).join(', ')}
          oninput={(e) => (def.trigger.config.patterns = e.currentTarget.value.split(',').map((s) => s.trim()).filter(Boolean))} />
      </div>
      <div class="field">
        <span class="label">{t('trigger.events')}</span>
        <div class="row wrap">
          {#each EVENTS as ev (ev)}
            <label class="check"><input type="checkbox" checked={((c.events as string[]) ?? []).includes(ev)}
              onchange={(e) => toggleEvent(ev, e.currentTarget.checked)} />{t(`trigger.event.${ev}`)}</label>
          {/each}
        </div>
      </div>
      <label class="check"><input type="checkbox" checked={!!c.recursive}
        onchange={(e) => (def.trigger.config.recursive = e.currentTarget.checked)} />{t('trigger.recursive')}</label>
    </div>
  {:else if def.trigger.type === 'cron'}
    <div class="row wrap">
      {#each CRON_PRESETS as p (p.expr)}
        <button type="button" class="btn btn-sm" class:btn-primary={c.expr === p.expr}
          onclick={() => (def.trigger.config.expr = p.expr)}>{t(p.label)}</button>
      {/each}
    </div>
    <div class="field">
      <label for="tw-cron">{t('trigger.cron_expr')}</label>
      <input id="tw-cron" class="input mono" class:invalid={err('expr')} bind:value={def.trigger.config.expr} />
      <span class="small" class:muted={!describeCron(String(c.expr ?? ''))}>
        {describeCron(String(c.expr ?? '')) ?? t('trigger.cron_custom')}
      </span>
      {#if err('expr')}<span class="error-text">{t(err('expr')!)}</span>{/if}
    </div>
  {:else if def.trigger.type === 'interval'}
    <div class="field narrow">
      <label for="tw-sec">{t('trigger.seconds')}</label>
      <input id="tw-sec" class="input" type="number" min="10" class:invalid={err('seconds')} bind:value={def.trigger.config.seconds} />
      {#if err('seconds')}<span class="error-text">{t(err('seconds')!)}</span>{/if}
    </div>
  {:else if def.trigger.type === 'hotkey'}
    <div class="field narrow">
      <label for="tw-hk">{t('trigger.accelerator')}</label>
      <input id="tw-hk" class="input mono" class:invalid={err('accelerator')} bind:value={def.trigger.config.accelerator} />
      {#if err('accelerator')}<span class="error-text">{t(err('accelerator')!)}</span>{/if}
    </div>
  {:else if def.trigger.type === 'startup'}
    <div class="field narrow">
      <label for="tw-delay">{t('trigger.delay')}</label>
      <input id="tw-delay" class="input" type="number" min="0" bind:value={def.trigger.config.delay_s} />
    </div>
  {:else}
    <p class="muted small">{t('trigger.manual_hint')}</p>
  {/if}
</Block>

<style>
  .types { display: flex; flex-wrap: wrap; gap: var(--space-2); }
  .type {
    display: inline-flex; align-items: center; gap: var(--space-2); height: var(--control-height); padding: 0 var(--space-3);
    font: 500 var(--text-sm) / 1 var(--font-body); color: var(--text-primary); cursor: pointer;
    background: var(--bg-primary); border: var(--border-width) solid var(--border); border-radius: var(--radius);
  }
  .type:hover { background: var(--bg-hover); }
  .type.active { background: var(--bg-selected); border-color: var(--block-when); box-shadow: inset 0 -3px 0 var(--block-when); }
  .glyph { color: var(--block-when); }
  .grid { display: grid; grid-template-columns: 1fr 1fr; gap: var(--space-3) var(--space-4); align-items: end; }
  .wide { grid-column: 1 / -1; }
  .narrow { max-width: 260px; }
  .row { display: flex; gap: var(--space-2); align-items: center; }
  .wrap { flex-wrap: wrap; gap: var(--space-2) var(--space-4); }
</style>
