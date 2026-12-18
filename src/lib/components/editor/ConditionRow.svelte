<script lang="ts">
  import type { Variable } from '../../editor/model';
  import { OPS_BY_TYPE, UNARY_OPS } from '../../editor/model';
  import type { ConditionLeaf, Op } from '../../api/types';
  import { t } from '../../i18n/index.svelte';

  // `leaf` es un proxy $state: se muta en sitio.
  let { leaf, vars, onremove }: {
    leaf: ConditionLeaf & { kind: 'leaf' }; vars: Variable[]; onremove: () => void;
  } = $props();

  const v = $derived(vars.find((x) => x.path === leaf.field));
  const ops = $derived<Op[]>(OPS_BY_TYPE[v?.type ?? 'any']);

  function setField(path: string) {
    leaf.field = path;
    const nv = vars.find((x) => x.path === path);
    if (!OPS_BY_TYPE[nv?.type ?? 'any'].includes(leaf.op)) leaf.op = OPS_BY_TYPE[nv?.type ?? 'any'][0]!;
  }
  function setValue(raw: string) {
    if (leaf.op === 'in') leaf.value = raw.split(',').map((s) => s.trim()).filter(Boolean);
    else if (v?.type === 'number' && raw.trim() !== '' && !Number.isNaN(Number(raw))) leaf.value = Number(raw);
    else leaf.value = raw;
  }
  const shown = $derived(Array.isArray(leaf.value) ? leaf.value.join(', ') : String(leaf.value ?? ''));
</script>

<div class="cond">
  <select class="select" aria-label="campo" value={leaf.field} onchange={(e) => setField(e.currentTarget.value)}>
    {#each vars as x (x.path)}<option value={x.path}>{x.label.startsWith('var.') ? t(x.label) : x.label}</option>{/each}
    {#if !v}<option value={leaf.field}>{leaf.field}</option>{/if}
  </select>
  <select class="select" aria-label="operador" bind:value={leaf.op}>
    {#each ops as o (o)}<option value={o}>{t(`op.${o}`)}</option>{/each}
  </select>
  {#if !UNARY_OPS.has(leaf.op)}
    <input class="input mono" aria-label="valor" value={shown} oninput={(e) => setValue(e.currentTarget.value)}
      placeholder={leaf.op === 'in' ? 'a, b, c' : ''} />
  {:else}
    <span></span>
  {/if}
  <button type="button" class="btn btn-ghost btn-icon" aria-label={t('editor.remove')} onclick={onremove}>✕</button>
</div>

<style>
  .cond { display: grid; grid-template-columns: minmax(160px, 1.2fr) minmax(140px, 1fr) minmax(140px, 1.4fr) auto; gap: var(--space-2); align-items: center; }
</style>
