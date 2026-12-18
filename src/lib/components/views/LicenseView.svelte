<script lang="ts">
  // Licencia: estado, consumo frente al plan, código de equipo y activación offline.
  // Activar está permitido en cualquier modo (también en solo lectura o caducada).
  import { onMount } from 'svelte';
  import { app, refreshLicense } from '../../stores/app.svelte';
  import { ipc } from '../../api/ipc';
  import { t, fmtDateTime, i18n } from '../../i18n/index.svelte';
  import { isAppError } from '../../api/types';
  import { formatGrace, groupCode, licenseTone, looksLikeJwt, usageRows } from '../../views/helpers';

  let code = $state<string | null>(null);
  let codeError = $state<string | null>(null);
  let copied = $state(false);
  let token = $state('');
  let activating = $state(false);
  let result = $state<{ tone: 'ok' | 'danger'; text: string } | null>(null);

  const l = $derived(app.license);
  const tone = $derived(l ? licenseTone(l) : 'ok');
  const rows = $derived(l ? usageRows(l) : []);
  const grace = $derived(formatGrace(l?.grace_remaining_s));
  const n = (x: number) => new Intl.NumberFormat(i18n.lang).format(x);

  onMount(() => {
    void refreshLicense();
    ipc.machineCode().then((r) => (code = r.machine_code)).catch((e) => (codeError = isAppError(e) ? e.message : String(e)));
  });

  async function copy() {
    if (!code) return;
    await navigator.clipboard.writeText(code);
    copied = true;
    setTimeout(() => (copied = false), 2000);
  }

  async function activate() {
    result = null;
    if (!looksLikeJwt(token)) { result = { tone: 'danger', text: t('license.err.format') }; return; }
    activating = true;
    try {
      app.license = await ipc.activateLicense(token.trim());
      token = '';
      result = { tone: 'ok', text: t('license.activated', { plan: app.license.plan }) };
    } catch (e) {
      result = { tone: 'danger', text: isAppError(e) ? e.message : String(e) };
    } finally {
      activating = false;
    }
  }
</script>

<div class="view">
  <header class="view-head">
    <div>
      <h1>{t('license.title')}</h1>
      <p class="muted small">{t('license.subtitle')}</p>
    </div>
  </header>

  {#if l}
    <section class="panel section status {tone}" aria-live="polite">
      <div class="row">
        <h2 class="grow mode">{t(`license.mode.${l.mode}`)}</h2>
        <span class="chip">{t('license.plan')}: {l.plan}</span>
      </div>
      <p class="small">{t(`license.explain.${l.mode}`, { days: l.trial_days_left ?? 0, d: grace.days, h: grace.hours })}</p>
      <dl class="facts small">
        {#if l.customer}<dt>{t('license.customer')}</dt><dd>{l.customer}</dd>{/if}
        {#if l.expires_at_ms}<dt>{t(l.mode === 'trial' ? 'license.trial_ends' : 'license.expires')}</dt><dd>{fmtDateTime(l.expires_at_ms)}</dd>{/if}
        {#if l.grace_remaining_s != null}<dt>{t('license.grace')}</dt><dd>{t('license.grace_left', { d: grace.days, h: grace.hours })}</dd>{/if}
      </dl>
    </section>

    <section class="panel section">
      <h3>{t('license.usage')}</h3>
      {#each rows as r (r.key)}
        <div class="usage">
          <span class="small">{t(`license.usage.${r.key}`)}</span>
          <span class="small num">{n(r.used)} / {r.limit > 0 ? n(r.limit) : t('license.unlimited')}</span>
          <div class="meter {r.tone}" role="meter" aria-label={t(`license.usage.${r.key}`)}
            aria-valuenow={r.used} aria-valuemin="0" aria-valuemax={r.limit || undefined}>
            <span style:width="{r.pct}%"></span>
          </div>
        </div>
      {/each}
    </section>
  {/if}

  <div class="cols">
    <section class="panel section">
      <h3>{t('license.machine_code')}</h3>
      <p class="small muted">{t('license.machine_help')}</p>
      {#if code}
        <div class="code-box" aria-label={t('license.machine_code')}>{groupCode(code)}</div>
        <div><button class="btn btn-sm" onclick={copy}>{copied ? t('license.copied') : t('license.copy')}</button></div>
      {:else if codeError}
        <p class="error-text">{codeError}</p>
      {:else}
        <p class="muted small">{t('common.loading')}</p>
      {/if}
    </section>

    <section class="panel section">
      <h3>{t('license.activate_title')}</h3>
      <label class="small muted" for="lic-key">{t('license.activate_help')}</label>
      <textarea id="lic-key" class="textarea" rows="4" spellcheck="false" bind:value={token}
        placeholder="eyJhbGciOiJFZERTQSIs…"></textarea>
      {#if result}<p class="notice {result.tone}" role="status">{result.text}</p>{/if}
      <div><button class="btn btn-primary" disabled={!token.trim() || activating} onclick={activate}>
        {activating ? t('license.activating') : t('license.activate')}</button></div>
    </section>
  </div>

  <p class="xs muted">{t('license.privacy')}</p>
</div>

<style>
  .status { border-left-width: 4px; }
  .status.ok { border-left-color: var(--success); }
  .status.warn { border-left-color: var(--warning); }
  .status.danger { border-left-color: var(--danger); }
  .status p { margin: 0; }
  .mode { margin: 0; }
  .facts { display: grid; grid-template-columns: auto 1fr; gap: var(--space-1) var(--space-4); margin: 0; }
  .facts dt { color: var(--text-secondary); }
  .facts dd { margin: 0; }
  .usage { display: grid; grid-template-columns: 1fr auto; gap: var(--space-1) var(--space-3); }
  .usage .meter { grid-column: 1 / -1; }
  .num { font-variant-numeric: tabular-nums; }
  .cols { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: var(--space-4); align-items: start; }
  .section p { margin: 0; }
</style>
