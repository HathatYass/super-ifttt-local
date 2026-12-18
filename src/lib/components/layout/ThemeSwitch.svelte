<script lang="ts">
  import { theme, setTheme } from '../../stores/theme.svelte';
  import { t } from '../../i18n/index.svelte';
  import type { Theme } from '../../api/types';
  const options: Theme[] = ['office', 'hacker'];
</script>

<div class="switch" role="radiogroup" aria-label={t('theme.label')}>
  {#each options as opt (opt)}
    <button
      type="button" role="radio" aria-checked={theme.current === opt} class="opt" class:active={theme.current === opt}
      onclick={() => setTheme(opt)}
    >{t(`theme.${opt}`)}</button>
  {/each}
</div>

<style>
  .switch { display: inline-flex; border: var(--border-width) solid var(--border); border-radius: var(--radius); overflow: hidden; }
  .opt {
    height: 28px; padding: 0 var(--space-3); border: 0; cursor: pointer;
    font: 500 var(--text-sm) / 1 var(--font-body); color: var(--text-secondary); background: var(--bg-elevated);
  }
  .opt + .opt { border-left: var(--border-width) solid var(--border); }
  .opt.active { background: var(--accent-primary); color: var(--text-on-accent); }
</style>
