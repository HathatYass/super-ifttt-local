<script lang="ts">
  import { app } from '../../stores/app.svelte';
  import { t, fmtTime } from '../../i18n/index.svelte';
  import type { LogLevel } from '../../api/types';

  const LEVELS: Record<LogLevel, string> = { 10: 'DEBUG', 20: 'INFO', 30: 'WARN', 40: 'ERROR', 50: 'CRIT' };
  const RENDER_MAX = 300; // v1: lista virtualizada para los 5000 del buffer

  let minLevel = $state<LogLevel>(20);
  let follow = $state(true);
  let onlySelected = $state(false);
  let box: HTMLDivElement | undefined = $state();

  const rows = $derived(
    app.logs
      .filter((l) => l.level >= minLevel && (!onlySelected || l.rule_id === app.selectedId))
      .slice(-RENDER_MAX),
  );

  $effect(() => {
    void rows.length;
    if (follow && box) box.scrollTop = box.scrollHeight;
  });
</script>

<section class="logs">
  <header>
    <h3>{t('logs.title')}</h3>
    <select class="select compact" bind:value={minLevel} aria-label={t('logs.level')}>
      <option value={10}>{t('logs.all')}</option>
      <option value={20}>INFO+</option>
      <option value={30}>WARN+</option>
      <option value={40}>ERROR</option>
    </select>
    <label class="check"><input type="checkbox" bind:checked={onlySelected} /> regla seleccionada</label>
    <label class="check"><input type="checkbox" bind:checked={follow} /> {t('logs.follow')}</label>
  </header>
  <div class="rows mono" bind:this={box}>
    {#each rows as l, i (l.ts + ':' + i)}
      <div class="row lvl-{l.level}">
        <span class="ts">{fmtTime(l.ts)}</span>
        <span class="lvl">{LEVELS[l.level]}</span>
        <span class="src">{l.source}</span>
        <span class="msg">{l.message}</span>
      </div>
    {:else}
      <p class="muted small">{t('logs.empty')}</p>
    {/each}
  </div>
</section>

<style>
  .logs {
    grid-area: logs; display: flex; flex-direction: column; min-height: 0;
    background: var(--bg-secondary); border-top: var(--border-width) solid var(--border);
  }
  header { display: flex; align-items: center; gap: var(--space-4); padding: var(--space-2) var(--space-4); }
  .compact { width: auto; min-height: 28px; padding: 2px var(--space-2); font-size: var(--text-sm); }
  .rows { flex: 1; overflow: auto; padding: 0 var(--space-4) var(--space-3); font-size: var(--text-xs); }
  .row { display: grid; grid-template-columns: 72px 48px 120px 1fr; gap: var(--space-3); padding: 1px 0; }
  .ts, .src { color: var(--text-secondary); }
  .src { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .lvl { font-weight: 600; }
  .lvl-10 .lvl { color: var(--log-debug); }
  .lvl-20 .lvl { color: var(--log-info); }
  .lvl-30 .lvl, .lvl-30 .msg { color: var(--log-warning); }
  .lvl-40 .lvl, .lvl-40 .msg, .lvl-50 .lvl, .lvl-50 .msg { color: var(--log-error); }
</style>
