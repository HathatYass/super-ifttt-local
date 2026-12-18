<script lang="ts">
  import { app, refreshRules } from '../../stores/app.svelte';
  import { ipc } from '../../api/ipc';
  import { t, fmtDateTime } from '../../i18n/index.svelte';
  import { triggerMeta } from '../../editor/model';
  import Toggle from '../ui/Toggle.svelte';

  let query = $state('');
  const visible = $derived(
    app.rules.filter((r) => r.name.toLowerCase().includes(query.trim().toLowerCase())),
  );

  async function toggle(id: string, enabled: boolean) {
    try { await ipc.setRuleEnabled(id, enabled); } finally { await refreshRules(); }
  }
</script>

<aside class="sidebar">
  <div class="head">
    <h2>{t('app.rules')}</h2>
    <button class="btn btn-primary btn-sm" onclick={() => (app.selectedId = 'new')}>+ {t('app.new_rule')}</button>
  </div>
  <input class="input" type="search" placeholder={t('app.search')} bind:value={query} />

  <ul class="list">
    {#each visible as r (r.id)}
      {@const status = app.running[r.id] ? 'running' : (r.last_status ?? 'never')}
      <li>
        <div
          class="item" class:is-selected={app.selectedId === r.id} role="button" tabindex="0"
          onclick={() => (app.selectedId = r.id)}
          onkeydown={(e) => e.key === 'Enter' && (app.selectedId = r.id)}
        >
          <span class="glyph" aria-hidden="true">{triggerMeta(r.trigger_type).glyph}</span>
          <span class="body">
            <span class="name">{r.name}</span>
            <span class="meta xs muted">
              <span class="dot {status}"></span>
              {t(`status.${status}`)}{r.last_run_at ? ` · ${fmtDateTime(r.last_run_at)}` : ''}
            </span>
          </span>
          <Toggle checked={r.enabled} label={t('editor.enabled')} onchange={(v) => toggle(r.id, v)} />
        </div>
      </li>
    {/each}
  </ul>
</aside>

<style>
  .sidebar {
    grid-area: side; display: flex; flex-direction: column; gap: var(--space-3); min-height: 0;
    padding: var(--space-4); background: var(--bg-secondary); border-right: var(--border-width) solid var(--border);
  }
  .head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-2); }
  .list { list-style: none; margin: 0; padding: 0; overflow: auto; display: flex; flex-direction: column; gap: var(--space-1); }
  .item {
    display: flex; align-items: center; gap: var(--space-3); width: 100%; padding: var(--space-2) var(--space-3);
    border-radius: var(--radius); cursor: pointer; color: var(--text-primary);
  }
  .item:hover { background: var(--bg-hover); }
  .item.is-selected { background: var(--bg-selected); }
  .glyph { width: 20px; text-align: center; color: var(--accent-warm); font-size: var(--text-lg); }
  .body { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
  .name { font-weight: 500; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .meta { display: flex; align-items: center; gap: var(--space-1); }
</style>
