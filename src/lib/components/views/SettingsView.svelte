<script lang="ts">
  // Ajustes: cada cambio se guarda al momento (set_setting, lista blanca en commands.rs).
  // Permitido también en solo lectura: apariencia, idioma e inicio no son automatizaciones.
  import { onMount } from 'svelte';
  import { app } from '../../stores/app.svelte';
  import { ipc } from '../../api/ipc';
  import { t, setLanguage } from '../../i18n/index.svelte';
  import { isAppError, type Settings } from '../../api/types';
  import ThemeSwitch from '../layout/ThemeSwitch.svelte';
  import Toggle from '../ui/Toggle.svelte';

  let s = $state<Settings | null>(null);
  let savedKey = $state<string | null>(null);
  let err = $state<{ key: string; text: string } | null>(null);
  let savedTimer: ReturnType<typeof setTimeout> | undefined;

  const RANGES = { engine_max_concurrency: [1, 32], logs_retention_days: [1, 365] } as const;

  onMount(async () => { s = await ipc.getSettings(); });

  async function save<K extends keyof Settings>(key: K, value: Settings[K]) {
    err = null;
    if (key in RANGES) {
      const [lo, hi] = RANGES[key as keyof typeof RANGES];
      const n = Number(value);
      if (!Number.isInteger(n) || n < lo || n > hi) { err = { key, text: t('settings.err.range', { lo, hi }) }; return; }
    }
    try {
      s = (await ipc.setSetting(key, value)).settings;
      if (key === 'ui_language') setLanguage(value as Settings['ui_language']);
      savedKey = key;
      clearTimeout(savedTimer);
      savedTimer = setTimeout(() => (savedKey = null), 1500);
    } catch (e) {
      err = { key, text: isAppError(e) ? e.message : String(e) };
    }
  }

  const ok = (k: string) => savedKey === k;
  const bad = (k: string) => (err?.key === k ? err.text : null);
</script>

<div class="view">
  <header class="view-head">
    <div>
      <h1>{t('settings.title')}</h1>
      <p class="muted small">{t('settings.subtitle')}</p>
    </div>
  </header>

  {#if s}
    <section class="panel section">
      <h3>{t('settings.appearance')}</h3>
      <div class="setting">
        <div><span class="label">{t('theme.label')}</span><p class="xs muted">{t('settings.theme_help')}</p></div>
        <ThemeSwitch />
      </div>
      <div class="setting">
        <div><label class="label" for="set-lang">{t('settings.language')}</label>
          <p class="xs muted">{t('settings.language_help')}</p></div>
        <div class="ctl">
          <select id="set-lang" class="select" value={s.ui_language}
            onchange={(e) => save('ui_language', e.currentTarget.value as Settings['ui_language'])}>
            <option value="es">Español</option>
            <option value="en">English (beta)</option>
          </select>
          {#if ok('ui_language')}<span class="xs saved">✓ {t('settings.saved')}</span>{/if}
        </div>
      </div>
    </section>

    <section class="panel section">
      <h3>{t('settings.startup')}</h3>
      <div class="setting">
        <div><span class="label">{t('settings.autostart')}</span><p class="xs muted">{t('settings.autostart_help')}</p></div>
        <div class="ctl">
          <Toggle checked={s.app_autostart} label={t('settings.autostart')} onchange={(v) => save('app_autostart', v)} />
          {#if ok('app_autostart')}<span class="xs saved">✓ {t('settings.saved')}</span>{/if}
        </div>
      </div>
      {#if bad('app_autostart')}<p class="error-text">{bad('app_autostart')}</p>{/if}
    </section>

    <section class="panel section">
      <h3>{t('settings.engine')}</h3>
      <div class="setting">
        <div><label class="label" for="set-conc">{t('settings.concurrency')}</label>
          <p class="xs muted">{t('settings.concurrency_help')}</p></div>
        <div class="ctl">
          <input id="set-conc" class="input num" type="number" min="1" max="32" value={s.engine_max_concurrency}
            class:invalid={bad('engine_max_concurrency')}
            onchange={(e) => save('engine_max_concurrency', Number(e.currentTarget.value))} />
          {#if ok('engine_max_concurrency')}<span class="xs saved">✓ {t('settings.saved')}</span>{/if}
        </div>
      </div>
      {#if bad('engine_max_concurrency')}<p class="error-text">{bad('engine_max_concurrency')}</p>{/if}
      <div class="setting">
        <div><label class="label" for="set-ret">{t('settings.retention')}</label>
          <p class="xs muted">{t('settings.retention_help')}</p></div>
        <div class="ctl">
          <input id="set-ret" class="input num" type="number" min="1" max="365" value={s.logs_retention_days}
            class:invalid={bad('logs_retention_days')}
            onchange={(e) => save('logs_retention_days', Number(e.currentTarget.value))} />
          {#if ok('logs_retention_days')}<span class="xs saved">✓ {t('settings.saved')}</span>{/if}
        </div>
      </div>
      {#if bad('logs_retention_days')}<p class="error-text">{bad('logs_retention_days')}</p>{/if}
      <div class="setting">
        <div><span class="label">{t('settings.engine_state')}</span>
          <p class="xs muted">{t(`app.engine.${app.engine.state}`, { attempt: app.engine.state === 'restarting' ? app.engine.attempt : 0 })}</p></div>
        <button class="btn btn-sm" onclick={() => ipc.restartEngine()}>{t('app.engine.restart')}</button>
      </div>
    </section>

    <section class="panel section">
      <h3>{t('settings.data')}</h3>
      <p class="small">{t('settings.data_help')}</p>
      <p class="code-box xs">%APPDATA%\SuperIFTTT</p>
    </section>
  {:else}
    <p class="muted">{t('common.loading')}</p>
  {/if}
</div>

<style>
  .setting { display: flex; align-items: center; justify-content: space-between; gap: var(--space-4);
    padding-top: var(--space-3); border-top: 1px solid var(--border); }
  .setting:first-of-type { border-top: 0; padding-top: 0; }
  .setting p { margin: var(--space-1) 0 0; max-width: 60ch; }
  .ctl { display: flex; align-items: center; gap: var(--space-2); flex: none; }
  .num { width: 96px; }
  .saved { color: var(--success); }
  .section > p { margin: 0; }
</style>
