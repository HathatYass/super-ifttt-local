<script lang="ts">
  // Contraseñas: el valor va UI → Rust → motor → Administrador de credenciales de Windows y
  // NUNCA vuelve. Esta pantalla solo ve referencias secret://tipo/nombre y metadatos.
  import { app, refreshSecrets } from '../../stores/app.svelte';
  import { ipc } from '../../api/ipc';
  import { t, fmtDateTime } from '../../i18n/index.svelte';
  import { isAppError, type SecretRefInfo } from '../../api/types';
  import {
    SECRET_KINDS, buildSecretRef, parseSecretRef, slugify, validateSecretForm, type SecretForm, type SecretKind,
  } from '../../views/helpers';

  const readOnly = $derived(app.license?.read_only ?? false);
  let editing = $state<string | null>(null); // ref que se reemplaza; null = alta
  let open = $state(false);
  let form = $state<SecretForm>({ kind: 'smtp', name: '', label: '', value: '' });
  let nameTouched = $state(false);
  let reveal = $state(false);
  let touched = $state(false);
  let saving = $state(false);
  let notice = $state<{ tone: 'ok' | 'danger'; text: string } | null>(null);

  const errors = $derived(validateSecretForm(form, app.secrets, editing));
  const shownErr = (k: string) => (touched ? errors.get(k) : undefined);
  const preview = $derived(form.name ? buildSecretRef(form.kind, form.name) : buildSecretRef(form.kind, '…'));

  function startNew() {
    form = { kind: 'smtp', name: '', label: '', value: '' };
    editing = null; nameTouched = false; touched = false; reveal = false; open = true; notice = null;
  }

  function startReplace(s: SecretRefInfo) {
    const p = parseSecretRef(s.ref)!;
    form = { kind: p.kind as SecretKind, name: p.name, label: s.label, value: '' };
    editing = s.ref; nameTouched = true; touched = false; reveal = false; open = true; notice = null;
  }

  function onLabel(v: string) {
    form.label = v;
    if (!nameTouched) form.name = slugify(v);
  }

  async function save() {
    touched = true;
    if (errors.size) return;
    saving = true;
    try {
      const ref = buildSecretRef(form.kind, form.name);
      await ipc.setSecret({ reference: ref, kind: form.kind, label: form.label.trim(), value: form.value });
      form.value = ''; // fuera de memoria de la UI cuanto antes
      open = false;
      notice = { tone: 'ok', text: t(editing ? 'secrets.replaced' : 'secrets.saved', { ref }) };
      await refreshSecrets();
    } catch (e) {
      notice = { tone: 'danger', text: isAppError(e) ? e.message : String(e) };
    } finally {
      saving = false;
    }
  }

  async function remove(s: SecretRefInfo) {
    notice = null;
    try {
      await ipc.deleteSecret(s.ref); // diálogo nativo de confirmación en Rust
      notice = { tone: 'ok', text: t('secrets.deleted', { ref: s.ref }) };
      await refreshSecrets();
    } catch (e) {
      if (isAppError(e) && e.code === 'CANCELLED') return;
      const ids = (isAppError(e) ? (e.details?.rule_ids as string[] | undefined) : undefined) ?? [];
      const names = ids.map((id) => app.rules.find((r) => r.id === id)?.name ?? id).join(', ');
      notice = { tone: 'danger', text: names ? t('secrets.in_use', { rules: names }) : (isAppError(e) ? e.message : String(e)) };
    }
  }
</script>

<div class="view">
  <header class="view-head">
    <div>
      <h1>{t('secrets.title')}</h1>
      <p class="muted small">{t('secrets.subtitle')}</p>
    </div>
    <button class="btn btn-primary" disabled={readOnly} onclick={startNew}>+ {t('secrets.new')}</button>
  </header>

  {#if readOnly}<p class="notice warn">{t('common.readonly_notice')}</p>{/if}
  {#if notice}<p class="notice {notice.tone}" role="status">{notice.text}</p>{/if}

  {#if open}
    <form class="panel section secret-form" onsubmit={(e) => { e.preventDefault(); void save(); }} autocomplete="off">
      <h3>{editing ? t('secrets.replace_title') : t('secrets.new_title')}</h3>
      <div class="grid">
        <div class="field">
          <label for="sec-kind">{t('secrets.kind')}</label>
          <select id="sec-kind" class="select" bind:value={form.kind} disabled={!!editing}>
            {#each SECRET_KINDS as k (k)}<option value={k}>{t(`secrets.kind.${k}`)}</option>{/each}
          </select>
        </div>
        <div class="field">
          <label for="sec-label">{t('secrets.label')}</label>
          <input id="sec-label" class="input" class:invalid={shownErr('label')} value={form.label}
            oninput={(e) => onLabel(e.currentTarget.value)} placeholder={t('secrets.label_ph')} maxlength="80" />
          {#if shownErr('label')}<span class="error-text">{t(shownErr('label')!)}</span>{/if}
        </div>
        <div class="field">
          <label for="sec-name">{t('secrets.name')}</label>
          <input id="sec-name" class="input mono" class:invalid={shownErr('name')} bind:value={form.name} disabled={!!editing}
            oninput={() => (nameTouched = true)} maxlength="64" spellcheck="false" />
          {#if shownErr('name')}<span class="error-text">{t(shownErr('name')!)}</span>
          {:else}<span class="xs muted mono">{preview}</span>{/if}
        </div>
        <div class="field">
          <label for="sec-value">{t('secrets.value')}</label>
          <div class="row nowrap">
            <input id="sec-value" class="input mono grow" class:invalid={shownErr('value')} type={reveal ? 'text' : 'password'}
              bind:value={form.value} autocomplete="new-password" spellcheck="false" />
            <button type="button" class="btn btn-sm" aria-pressed={reveal} onclick={() => (reveal = !reveal)}>
              {reveal ? t('secrets.hide') : t('secrets.show')}</button>
          </div>
          {#if shownErr('value')}<span class="error-text">{t(shownErr('value')!)}</span>{/if}
        </div>
      </div>
      <p class="xs muted">{t('secrets.where')}</p>
      <div class="row">
        <button type="submit" class="btn btn-primary" disabled={saving}>{saving ? t('editor.saving') : t('secrets.save')}</button>
        <button type="button" class="btn btn-ghost" onclick={() => { form.value = ''; open = false; }}>{t('common.cancel')}</button>
      </div>
    </form>
  {/if}

  <div class="panel list">
    {#if app.secrets.length === 0}
      <p class="muted empty">{t('secrets.empty')}</p>
    {:else}
      <table class="table">
        <thead><tr>
          <th>{t('secrets.label')}</th><th>{t('secrets.ref')}</th><th>{t('secrets.kind')}</th>
          <th class="num">{t('secrets.used_by')}</th><th>{t('secrets.last_used')}</th><th></th>
        </tr></thead>
        <tbody>
          {#each app.secrets as s (s.ref)}
            <tr class="secret-row">
              <td>{s.label}</td>
              <td class="mono xs nowrap-cell">{s.ref}</td>
              <td>{t(`secrets.kind.${s.kind}`)}</td>
              <td class="num">{s.used_by}</td>
              <td class="muted">{s.last_used_at ? fmtDateTime(s.last_used_at) : t('secrets.never')}</td>
              <td class="actions">
                <button class="btn btn-sm" disabled={readOnly} onclick={() => startReplace(s)}>{t('secrets.replace')}</button>
                <button class="btn btn-sm btn-danger" disabled={readOnly || s.used_by > 0}
                  title={s.used_by > 0 ? t('secrets.cant_delete') : ''} onclick={() => remove(s)}>{t('editor.delete')}</button>
              </td>
            </tr>
          {/each}
        </tbody>
      </table>
    {/if}
  </div>
</div>

<style>
  .grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-3) var(--space-4); }
  .nowrap { flex-wrap: nowrap; }
  .list { padding: 0; overflow: hidden; }
  .empty { padding: var(--space-5); text-align: center; margin: 0; }
  .actions { white-space: nowrap; text-align: right; }
  .nowrap-cell { white-space: nowrap; }
  .actions .btn + .btn { margin-left: var(--space-2); }
  .secret-form p { margin: 0; }
</style>
