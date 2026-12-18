<script lang="ts">
  import Self from './ConditionGroup.svelte';
  import ConditionRow from './ConditionRow.svelte';
  import { emptyGroup, newLeaf, MAX_UI_DEPTH, type CondGroup, type Variable } from '../../editor/model';
  import { t } from '../../i18n/index.svelte';

  // `group` es un proxy $state del editor: se muta en sitio (no se reasigna).
  let { group, vars, depth = 0, onremove }: {
    group: CondGroup; vars: Variable[]; depth?: number; onremove?: () => void;
  } = $props();
</script>

<div class="group" class:nested={depth > 0} class:any={group.mode === 'any'}>
  {#if group.items.length > 0 || depth > 0}
    <div class="bar">
      <div class="seg" role="radiogroup" aria-label="modo">
        <button type="button" class:active={group.mode === 'all'} onclick={() => (group.mode = 'all')}>{t('editor.mode_all')}</button>
        <button type="button" class:active={group.mode === 'any'} onclick={() => (group.mode = 'any')}>{t('editor.mode_any')}</button>
      </div>
      <label class="check"><input type="checkbox" bind:checked={group.negate} />{t('editor.negate')}</label>
      {#if onremove}
        <button type="button" class="btn btn-ghost btn-sm" onclick={onremove}>{t('editor.remove')}</button>
      {/if}
    </div>
  {/if}

  {#each group.items as item, i (i)}
    {#if item.kind === 'leaf'}
      <ConditionRow leaf={item} {vars} onremove={() => group.items.splice(i, 1)} />
    {:else}
      <Self group={item} {vars} depth={depth + 1} onremove={() => group.items.splice(i, 1)} />
    {/if}
  {:else}
    <p class="muted small">{t('editor.always')}</p>
  {/each}

  <div class="actions">
    <button type="button" class="btn btn-sm" onclick={() => group.items.push(newLeaf(vars))}>+ {t('editor.add_condition')}</button>
    {#if depth + 1 < MAX_UI_DEPTH}
      <button type="button" class="btn btn-sm btn-ghost"
        onclick={() => group.items.push({ ...emptyGroup(group.mode === 'all' ? 'any' : 'all'), items: [newLeaf(vars)] })}>
        + {t('editor.add_group')}
      </button>
    {/if}
  </div>
</div>

<style>
  .group { display: flex; flex-direction: column; gap: var(--space-2); }
  .nested { padding: var(--space-3); border: var(--border-width) dashed var(--border); border-radius: var(--radius); background: var(--bg-primary); }
  .bar { display: flex; align-items: center; gap: var(--space-4); }
  .seg { display: inline-flex; border: var(--border-width) solid var(--border); border-radius: var(--radius); overflow: hidden; }
  .seg button {
    height: 26px; padding: 0 var(--space-3); border: 0; cursor: pointer;
    font: 600 var(--text-xs) / 1 var(--font-body); color: var(--text-secondary); background: var(--bg-elevated);
  }
  .seg button + button { border-left: var(--border-width) solid var(--border); }
  .seg button.active { background: var(--block-if); color: var(--text-on-accent); }
  .actions { display: flex; gap: var(--space-2); }
</style>
