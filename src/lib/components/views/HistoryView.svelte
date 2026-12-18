<script lang="ts">
  // Historial de ejecuciones: lista paginada (before_id) + detalle con pasos, salidas y registro.
  // Todo lo que llega del motor ya está redactado (secretos → [REDACTADO]).
  import { untrack } from 'svelte';
  import { app, go, manifests } from '../../stores/app.svelte';
  import { ipc } from '../../api/ipc';
  import { t, fmtDateTime, fmtTime, i18n } from '../../i18n/index.svelte';
  import { triggerMeta } from '../../editor/model';
  import { FILTER_STATUSES, formatDuration, reasonKey } from '../../views/helpers';
  import type { ExecStatus, ExecutionDetail, ExecutionSummary, LogEvent } from '../../api/types';

  const PAGE = 50;
  let ruleId = $state(app.historyRuleId ?? '');
  let status = $state<ExecStatus | ''>('');
  let rows = $state<ExecutionSummary[]>([]);
  let more = $state(false);
  let loading = $state(false);
  let error = $state<string | null>(null);
  let selected = $state<ExecutionDetail | null>(null);
  let detailLogs = $state<LogEvent[] | null>(null);

  const ruleName = (id: string) => app.rules.find((r) => r.id === id)?.name ?? t('history.deleted_rule');
  const pluginName = (id: string) => {
    const m = manifests().get(id);
    return m ? (m.name[i18n.lang] ?? m.name.es) : id;
  };
  const reason = (code: string | null, msg: string | null) => {
    const k = reasonKey(code);
    const label = k ? t(k) : '';
    return label && label !== k ? label : (msg ?? code ?? '');
  };

  async function load(append = false) {
    loading = true; error = null;
    try {
      const page = await ipc.listExecutions({
        ruleId: ruleId || undefined, status: status || undefined, limit: PAGE,
        beforeId: append ? rows.at(-1)?.id : undefined,
      });
      rows = append ? [...rows, ...page] : page;
      more = page.length === PAGE;
    } catch (e) {
      error = (e as { message?: string }).message ?? String(e);
    } finally {
      loading = false;
    }
  }

  async function open(id: number) {
    detailLogs = null;
    selected = await ipc.getExecution(id);
  }

  async function showLogs() {
    if (selected) detailLogs = (await ipc.queryLogs({ executionId: selected.id, limit: 500 })).reverse();
  }

  // Filtros → recarga desde la primera página.
  $effect(() => {
    void ruleId; void status;
    untrack(() => { selected = null; void load(); });
  });

  // Ejecución terminada en vivo → refrescar la primera página (sin perder la selección).
  let tickTimer: ReturnType<typeof setTimeout> | undefined;
  $effect(() => {
    if (app.executionTick === 0) return;
    void app.executionTick;
    untrack(() => {
      clearTimeout(tickTimer);
      tickTimer = setTimeout(() => {
        if (rows.length <= PAGE) void load();
        if (selected && (selected.status === 'running' || selected.status === 'queued')) void open(selected.id);
      }, 400);
    });
    return () => clearTimeout(tickTimer);
  });
</script>

<div class="view history">
  <header class="view-head">
    <div>
      <h1>{t('history.title')}</h1>
      <p class="muted small">{t('history.subtitle')}</p>
    </div>
    <div class="row filters">
      <select class="select" aria-label={t('history.filter_rule')} bind:value={ruleId}>
        <option value="">{t('history.all_rules')}</option>
        {#each app.rules as r (r.id)}<option value={r.id}>{r.name}</option>{/each}
      </select>
      <select class="select" aria-label={t('history.filter_status')} bind:value={status}>
        <option value="">{t('history.all_status')}</option>
        {#each FILTER_STATUSES as s (s)}<option value={s}>{t(`status.${s}`)}</option>{/each}
      </select>
      <button class="btn" onclick={() => load()} disabled={loading}>↻ {t('history.refresh')}</button>
    </div>
  </header>

  {#if error}<p class="notice danger" role="alert">{error}</p>{/if}

  <div class="split" class:open={selected}>
    <div class="panel list">
      {#if rows.length === 0 && !loading}
        <p class="muted empty">{t('history.empty')}</p>
      {:else}
        <table class="table">
          <thead>
            <tr>
              <th class="c-status">{t('history.col.status')}</th><th class="c-rule">{t('history.col.rule')}</th>
              <th class="c-start">{t('history.col.started')}</th><th class="num c-dur">{t('history.col.duration')}</th>
              <th>{t('history.col.detail')}</th>
            </tr>
          </thead>
          <tbody>
            {#each rows as e (e.id)}
              <tr class="clickable" class:is-selected={selected?.id === e.id} tabindex="0"
                onclick={() => open(e.id)} onkeydown={(k) => k.key === 'Enter' && open(e.id)}>
                <td class="nowrap"><span class="dot {e.status}"></span> {t(`status.${e.status}`)}</td>
                <td class="ellipsis">
                  <span class="glyph" aria-hidden="true">{triggerMeta(e.trigger_type).glyph}</span>
                  {e.rule_name ?? ruleName(e.rule_id)}
                </td>
                <td class="nowrap">{e.started_at ? fmtDateTime(e.started_at) : '—'}</td>
                <td class="num">{formatDuration(e.duration_ms, i18n.lang)}</td>
                <td class="ellipsis muted">{reason(e.skip_reason ?? e.error_code, e.error_message)}</td>
              </tr>
            {/each}
          </tbody>
        </table>
        {#if more}
          <div class="more"><button class="btn btn-sm" disabled={loading} onclick={() => load(true)}>{t('history.load_more')}</button></div>
        {/if}
      {/if}
    </div>

    {#if selected}
      <aside class="panel detail" aria-label={t('history.detail')}>
        <div class="row">
          <h3 class="grow">#{selected.id} · {t(`status.${selected.status}`)}</h3>
          <button class="btn btn-ghost btn-icon btn-sm" aria-label={t('common.close')} onclick={() => (selected = null)}>✕</button>
        </div>
        <dl class="facts small">
          <dt>{t('history.col.rule')}</dt>
          <dd><button class="link" onclick={() => { app.selectedId = selected!.rule_id; go('rules'); }}>{ruleName(selected.rule_id)}</button>
            <span class="muted xs">rev {selected.rule_revision}</span></dd>
          <dt>{t('history.trigger')}</dt><dd>{t(triggerMeta(selected.trigger_type).label)}</dd>
          <dt>{t('history.col.started')}</dt><dd>{selected.started_at ? fmtDateTime(selected.started_at) : '—'}</dd>
          <dt>{t('history.col.duration')}</dt><dd>{formatDuration(selected.duration_ms, i18n.lang)}</dd>
          {#if selected.skip_reason || selected.error_code}
            <dt>{t('history.col.detail')}</dt><dd>{reason(selected.skip_reason ?? selected.error_code, selected.error_message)}</dd>
          {/if}
        </dl>

        {#if Object.keys(selected.trigger_payload).length}
          <details><summary class="small">{t('history.payload')}</summary>
            <pre class="json">{JSON.stringify(selected.trigger_payload, null, 2)}</pre></details>
        {/if}

        <h3>{t('history.steps')}</h3>
        {#if selected.steps.length === 0}
          <p class="muted small">{t('history.no_steps')}</p>
        {:else}
          <ol class="steps">
            {#each selected.steps as s (s.id)}
              <li class="step-rec">
                <div class="row small">
                  <span class="dot {s.status}"></span>
                  <strong class="grow">{s.step_index + 1}. {pluginName(s.plugin_id)}</strong>
                  {#if s.attempt > 1}<span class="chip">{t('history.attempt', { n: s.attempt })}</span>{/if}
                  <span class="muted xs">{formatDuration(s.finished_at ? s.finished_at - s.started_at : null, i18n.lang)}</span>
                </div>
                {#if s.error_message || s.error_code}<p class="error-text">{s.error_code}: {s.error_message}</p>{/if}
                {#if s.output && Object.keys(s.output).length}
                  <details><summary class="xs muted">{t('history.output')}</summary>
                    <pre class="json">{JSON.stringify(s.output, null, 2)}</pre></details>
                {/if}
              </li>
            {/each}
          </ol>
        {/if}

        {#if detailLogs === null}
          <button class="btn btn-sm" onclick={showLogs}>{t('history.show_logs')}</button>
        {:else if detailLogs.length === 0}
          <p class="muted small">{t('logs.empty')}</p>
        {:else}
          <pre class="json">{detailLogs.map((l) => `${fmtTime(l.ts)}  ${l.source}  ${l.message}`).join('\n')}</pre>
        {/if}
      </aside>
    {/if}
  </div>
</div>

<style>
  .history { max-width: none; }
  .filters .select { width: auto; min-width: 200px; }
  .list .table { table-layout: fixed; }
  .c-status { width: 150px; }
  .c-rule { width: 32%; }
  .c-start { width: 140px; }
  .c-dur { width: 96px; }
  .split { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--space-4); align-items: start; }
  .split.open { grid-template-columns: minmax(0, 1fr) minmax(320px, 420px); }
  .list { padding: 0; overflow: hidden; }
  .empty { padding: var(--space-5); text-align: center; margin: 0; }
  .nowrap { white-space: nowrap; }
  .glyph { display: inline-block; width: 1.4em; color: var(--accent-warm); }
  .more { display: flex; justify-content: center; padding: var(--space-3); }
  .detail { display: flex; flex-direction: column; gap: var(--space-3); padding: var(--space-4); position: sticky; top: var(--space-4); }
  .detail h3 { margin: 0; }
  .facts { display: grid; grid-template-columns: auto 1fr; gap: var(--space-1) var(--space-3); margin: 0; }
  .facts dt { color: var(--text-secondary); }
  .facts dd { margin: 0; min-width: 0; overflow-wrap: anywhere; }
  .link { background: none; border: 0; padding: 0; color: inherit; text-decoration: underline; cursor: pointer; font: inherit; text-align: left; }
  .steps { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--space-2); }
  .step-rec { display: flex; flex-direction: column; gap: var(--space-1); padding: var(--space-2) var(--space-3);
    border: var(--border-width) solid var(--border); border-radius: var(--radius-sm); background: var(--bg-elevated); }
  .step-rec p { margin: 0; }
</style>
