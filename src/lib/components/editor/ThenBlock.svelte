<script lang="ts">
  import type { PluginManifest, RuleDefinition, SecretRefInfo } from '../../api/types';
  import { addStep, availableVariables, moveStep, removeStep, type FieldErrors } from '../../editor/model';
  import { i18n, t } from '../../i18n/index.svelte';
  import Block from './Block.svelte';
  import ActionStep from './ActionStep.svelte';

  let { def, manifests, secrets, errors }: {
    def: RuleDefinition; manifests: Map<string, PluginManifest>; secrets: SecretRefInfo[]; errors: FieldErrors;
  } = $props();

  let picking = $state(false);
  const all = $derived([...manifests.values()]);
</script>

<Block kind="then" label={t('editor.then')} hint={t('editor.then_hint')}
  error={errors.get('actions') ? t(errors.get('actions')!) : undefined}>
  {#each def.actions as step, i (step.id)}
    <ActionStep {step} index={i} count={def.actions.length} manifest={manifests.get(step.plugin)}
      vars={availableVariables(def, i, manifests)} {secrets} {errors}
      onmove={(d) => moveStep(def, i, d)} onremove={() => removeStep(def, i)} />
  {/each}

  {#if picking}
    <div class="picker" role="listbox" aria-label={t('editor.choose_action')}>
      {#each all as m (m.id)}
        <button type="button" class="pick" role="option" aria-selected="false"
          onclick={() => { addStep(def, m); picking = false; }}>
          <span class="pname">{m.name[i18n.lang] ?? m.name.es}</span>
          <span class="xs muted">{m.description[i18n.lang] ?? m.description.es}</span>
        </button>
      {/each}
    </div>
  {:else}
    <div><button type="button" class="btn" onclick={() => (picking = true)}>+ {t('editor.add_action')}</button></div>
  {/if}
</Block>

<style>
  .picker { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: var(--space-2); }
  .pick {
    display: flex; flex-direction: column; gap: 2px; text-align: left; padding: var(--space-3); cursor: pointer;
    color: var(--text-primary); background: var(--bg-primary); border: var(--border-width) solid var(--border); border-radius: var(--radius);
  }
  .pick:hover { background: var(--bg-hover); border-color: var(--accent-secondary); }
  .pname { font-weight: 600; font-size: var(--text-sm); }
</style>
