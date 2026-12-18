<script lang="ts">
  import { app, go, type View } from '../../stores/app.svelte';
  import { ipc } from '../../api/ipc';
  import { t } from '../../i18n/index.svelte';
  import ThemeSwitch from './ThemeSwitch.svelte';

  const engineLabel = $derived.by(() => {
    const e = app.engine;
    if (e.state === 'restarting') return t('app.engine.restarting', { attempt: e.attempt });
    return t(`app.engine.${e.state}`);
  });
  const tabs: View[] = ['rules', 'history', 'secrets', 'license', 'settings'];

  const licenseLabel = $derived.by(() => {
    const l = app.license;
    if (!l) return '';
    if (l.read_only) return t('app.license.readonly');
    if (l.mode === 'trial') return t('app.license.trial', { days: l.trial_days_left ?? 0 });
    return t('app.license.licensed', { plan: l.plan });
  });
</script>

<header class="topbar">
  <h1 class="app-title">{t('app.title')}</h1>
  <span class="chip engine" title={app.engine.state === 'failed' ? app.engine.reason : engineLabel}>
    <span class="dot" class:success={app.engine.state === 'running'} class:failed={app.engine.state === 'failed'}
      class:running={app.engine.state === 'starting' || app.engine.state === 'restarting'}></span>
    <span class="engine-label">{engineLabel}</span>
  </span>
  {#if app.engine.state === 'failed'}
    <button class="btn btn-sm btn-danger" onclick={() => ipc.restartEngine()}>{t('app.engine.restart')}</button>
  {/if}
  {#if licenseLabel}
    <button type="button" class="chip license-chip" class:warn={app.license?.read_only || !app.license?.can_execute}
      onclick={() => go('license')}>{licenseLabel}</button>
  {/if}
  <nav class="tabs" aria-label={t('nav.label')}>
    {#each tabs as v (v)}
      <button type="button" class="tab" class:active={app.view === v} aria-current={app.view === v ? 'page' : undefined}
        onclick={() => go(v)}>{t(`nav.${v}`)}</button>
    {/each}
  </nav>
  <div class="spacer"></div>
  <div class="theme"><ThemeSwitch /></div>
</header>

<style>
  .topbar {
    grid-area: top; display: flex; align-items: center; gap: var(--space-3);
    padding: 0 var(--space-4); background: var(--bg-secondary); border-bottom: var(--border-width) solid var(--border);
  }
  .app-title { font-size: var(--text-lg); margin-right: var(--space-3); }
  .spacer { flex: 1; }
  .topbar > :not(.spacer) { flex: none; }
  .app-title, .chip { white-space: nowrap; }
  /* Ventanas estrechas (mín. 960 px): el tema sigue en Ajustes y Ctrl+Mayús+T; el estado del motor, en el punto + tooltip. */
  @media (max-width: 1180px) {
    .theme { display: none; }
    .engine-label { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
    .tabs { margin-left: var(--space-2); }
  }
  .warn { border-color: var(--danger); color: var(--danger); }
  .license-chip { cursor: pointer; font: inherit; font-size: var(--text-xs); }
  .tabs { display: flex; gap: var(--space-1); margin-left: var(--space-4); }
  .tab {
    height: 32px; padding: 0 var(--space-3); border: var(--border-width) solid transparent; border-radius: var(--radius);
    background: transparent; color: var(--text-secondary); cursor: pointer; font: 500 var(--text-sm) / 1 var(--font-body);
  }
  .tab:hover { background: var(--bg-hover); color: var(--text-primary); }
  .tab.active { background: var(--bg-elevated); border-color: var(--border); color: var(--text-primary); }
</style>
