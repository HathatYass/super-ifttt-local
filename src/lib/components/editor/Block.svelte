<script lang="ts">
  // Marco visual común de Cuándo / Si / Entonces: nodo sobre la línea vertical + etiqueta + panel.
  import type { Snippet } from 'svelte';
  let { kind, label, hint, error, children }: {
    kind: 'when' | 'if' | 'then'; label: string; hint: string; error?: string; children: Snippet;
  } = $props();
</script>

<section class="block {kind}" aria-label={label}>
  <span class="node" aria-hidden="true"></span>
  <header>
    <span class="block-label">{label}</span>
    <span class="muted small">{hint}</span>
  </header>
  <div class="panel content" class:invalid={!!error}>
    {@render children()}
    {#if error}<p class="error-text">{error}</p>{/if}
  </div>
</section>

<style>
  .block { position: relative; padding-left: var(--space-6); }
  /* Nodo sobre la "espina" vertical que dibuja .spine en RuleEditor */
  .node {
    position: absolute; left: 3px; top: 4px; width: 14px; height: 14px;
    border-radius: var(--radius-sm); border: var(--border-width) solid var(--bg-primary);
  }
  .when .node { background: var(--block-when); }
  .if .node { background: var(--block-if); }
  .then .node { background: var(--block-then); }
  header { display: flex; align-items: baseline; gap: var(--space-3); margin-bottom: var(--space-2); }
  .block-label {
    font: 600 var(--text-sm) / 1.6 var(--font-title); text-transform: uppercase; letter-spacing: 0.08em;
    padding: 0 var(--space-2); border-radius: var(--radius-sm); color: var(--text-on-warm);
  }
  .when .block-label { background: var(--block-when); }
  .if .block-label { background: var(--block-if); color: var(--text-on-accent); }
  .then .block-label { background: var(--block-then); color: var(--bg-elevated); }
  .content { padding: var(--space-4); display: flex; flex-direction: column; gap: var(--space-4); }
  .content.invalid { border-color: var(--danger); }
</style>
