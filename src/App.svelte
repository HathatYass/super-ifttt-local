<script lang="ts">
  import { onMount } from 'svelte';
  import { app, bootstrap } from './lib/stores/app.svelte';
  import { toggleTheme } from './lib/stores/theme.svelte';
  import { t } from './lib/i18n/index.svelte';
  import TopBar from './lib/components/layout/TopBar.svelte';
  import RuleList from './lib/components/rules/RuleList.svelte';
  import RuleEditor from './lib/components/editor/RuleEditor.svelte';
  import LogViewer from './lib/components/logs/LogViewer.svelte';
  import HistoryView from './lib/components/views/HistoryView.svelte';
  import SecretsView from './lib/components/views/SecretsView.svelte';
  import LicenseView from './lib/components/views/LicenseView.svelte';
  import SettingsView from './lib/components/views/SettingsView.svelte';

  onMount(() => {
    const cleanup = bootstrap();
    return () => void cleanup.then((f) => f());
  });

  function onkeydown(e: KeyboardEvent) {
    // Ctrl+Shift+T: alternar tema
    if (e.ctrlKey && e.shiftKey && e.key.toLowerCase() === 't') { e.preventDefault(); void toggleTheme(); }
  }
</script>

<svelte:window {onkeydown} />

<div class="shell" class:wide={app.view !== 'rules'}>
  <TopBar />
  {#if app.view === 'rules'}<RuleList />{/if}
  <main class="main">
    {#if app.view === 'history'}
      <HistoryView />
    {:else if app.view === 'secrets'}
      <SecretsView />
    {:else if app.view === 'license'}
      <LicenseView />
    {:else if app.view === 'settings'}
      <SettingsView />
    {:else if app.selectedId}
      {#key app.selectedId}<RuleEditor ruleId={app.selectedId} />{/key}
    {:else}
      <div class="empty">
        <h2>{t('app.empty_title')}</h2>
        <p class="muted">{t('app.empty_body')}</p>
        <button class="btn btn-primary" onclick={() => (app.selectedId = 'new')}>+ {t('app.new_rule')}</button>
      </div>
    {/if}
  </main>
  <LogViewer />
</div>

<style>
  .shell {
    height: 100%;
    display: grid;
    grid-template-columns: var(--sidebar-width) minmax(0, 1fr);
    grid-template-rows: 52px minmax(0, 1fr) var(--logpanel-height);
    grid-template-areas: 'top top' 'side main' 'side logs';
  }
  /* Pantallas sin lista de reglas: el contenido ocupa todo el ancho; el registro sigue abajo. */
  .shell.wide { grid-template-areas: 'top top' 'main main' 'logs logs'; }
  .main { grid-area: main; overflow: auto; background: var(--bg-primary); }
  .empty { height: 100%; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: var(--space-3); }
</style>
