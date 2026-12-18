<script lang="ts">
  // Formulario generado desde manifest.params_schema (JSON Schema).
  //   x-secret      → selector de secretos (valor = secret://…, nunca el secreto)
  //   enum          → select (textos de "x-enum-labels" si los hay)
  //   string        → input / textarea (x-multiline) + insertar variable {{…}}
  //   integer/number→ number
  //   boolean       → checkbox
  //   object+additionalProperties → editor clave/valor
  //   sin tipo      → JSON libre
  import type { JsonSchema, SecretRefInfo } from '../../api/types';
  import type { FieldErrors, Variable } from '../../editor/model';
  import { ipc } from '../../api/ipc';
  import { t } from '../../i18n/index.svelte';

  let { schema, params, vars, secrets, errors, errPrefix, idPrefix }: {
    schema: JsonSchema; params: Record<string, unknown>; vars: Variable[]; secrets: SecretRefInfo[];
    errors: FieldErrors; errPrefix: string; idPrefix: string;
  } = $props();

  const fields = $derived(Object.entries(schema.properties ?? {}));
  const required = $derived(new Set(schema.required ?? []));
  const err = (k: string) => errors.get(`${errPrefix}/${k}`);
  // "x-widget": "file" | "folder" en el manifiesto; si falta (plugins antiguos), se deduce por el nombre (S-15).
  const pathWidget = (k: string, s: JsonSchema): 'file' | 'folder' | null =>
    s['x-widget'] === 'file' || s['x-widget'] === 'folder' ? s['x-widget']
      : /(^|_)(path|source|destination)$/.test(k) ? 'file' : null;

  function insertVar(k: string, path: string) {
    params[k] = `${String(params[k] ?? '')}{{${path}}}`;
  }
  async function browse(k: string, kind: 'file' | 'folder') {
    const p = await ipc.pickPath({ kind });
    if (p) params[k] = p;
  }
  const kv = (k: string) => Object.entries((params[k] as Record<string, string>) ?? {});
  function setKv(k: string, rows: [string, string][]) {
    params[k] = Object.fromEntries(rows.filter(([key]) => key.trim() !== ''));
  }
  const varLabel = (v: Variable) => (v.label.startsWith('var.') ? t(v.label) : v.label);
</script>

<div class="form">
  {#each fields as [k, s] (k)}
    {@const id = `${idPrefix}-${k}`}
    {@const label = (s.title ?? k) + (required.has(k) ? ' *' : '')}
    <div class="field" class:wide={s['x-multiline'] || s.type === 'object' || (!s.type && !s.enum)}>
      {#if s.type !== 'boolean'}<label for={id}>{label}</label>{/if}

      {#if s['x-secret']}
        <select {id} class="select" class:invalid={err(k)} value={params[k] ?? ''}
          onchange={(e) => (params[k] = e.currentTarget.value || undefined)}>
          <option value="">{t('editor.secret_pick')}</option>
          {#each secrets as sec (sec.ref)}<option value={sec.ref}>{sec.label} — {sec.ref}</option>{/each}
        </select>
      {:else if s.enum}
        <select {id} class="select" bind:value={params[k]}>
          {#each s.enum as opt (String(opt))}<option value={opt}>{s['x-enum-labels']?.[String(opt)] ?? String(opt)}</option>{/each}
        </select>
      {:else if s.type === 'boolean'}
        <label class="check"><input {id} type="checkbox" checked={Boolean(params[k])}
          onchange={(e) => (params[k] = e.currentTarget.checked)} />{s.title ?? k}</label>
      {:else if s.type === 'integer' || s.type === 'number'}
        <input {id} class="input" type="number" min={s.minimum} max={s.maximum} class:invalid={err(k)}
          value={params[k] ?? ''} oninput={(e) => (params[k] = e.currentTarget.value === '' ? undefined : Number(e.currentTarget.value))} />
      {:else if s.type === 'object'}
        <div class="kv">
          {#each kv(k) as [key, val], i (i)}
            <div class="kv-row">
              <input class="input mono" aria-label={t('editor.key')} value={key}
                oninput={(e) => { const r = kv(k); r[i] = [e.currentTarget.value, val]; setKv(k, r); }} />
              <input class="input mono" aria-label={t('editor.value')} value={val}
                oninput={(e) => { const r = kv(k); r[i] = [key, e.currentTarget.value]; setKv(k, r); }} />
              <button type="button" class="btn btn-ghost btn-icon" aria-label={t('editor.remove')}
                onclick={() => setKv(k, kv(k).filter((_, j) => j !== i))}>✕</button>
            </div>
          {/each}
          <button type="button" class="btn btn-sm" onclick={() => setKv(k, [...kv(k), [`X-Clave-${kv(k).length + 1}`, '']])}>+ {t('editor.add_row')}</button>
        </div>
      {:else if s.type === 'string'}
        <div class="with-vars">
          {#if s['x-multiline']}
            <textarea {id} class="textarea" class:invalid={err(k)} bind:value={params[k]}></textarea>
          {:else}
            <input {id} class="input mono" class:invalid={err(k)} bind:value={params[k]} />
          {/if}
          {#if pathWidget(k, s)}
            <button type="button" class="btn" onclick={() => browse(k, pathWidget(k, s)!)}>{t('editor.pick')}</button>
          {/if}
          {#if !s['x-no-template']}
            <select class="select vars" aria-label={t('editor.insert_var')} value=""
              onchange={(e) => { if (e.currentTarget.value) insertVar(k, e.currentTarget.value); e.currentTarget.value = ''; }}>
              <option value="">{'{{ }}'}</option>
              {#each vars as v (v.path)}<option value={v.path}>{varLabel(v)}</option>{/each}
            </select>
          {/if}
        </div>
      {:else}
        <textarea {id} class="textarea" value={params[k] === undefined ? '' : JSON.stringify(params[k], null, 2)}
          onchange={(e) => { try { params[k] = e.currentTarget.value.trim() ? JSON.parse(e.currentTarget.value) : undefined; } catch { /* se marca al guardar */ } }}></textarea>
      {/if}

      {#if err(k)}<span class="error-text">{err(k)!.startsWith('editor.') ? t(err(k)!) : err(k)}</span>{/if}
    </div>
  {/each}
</div>

<style>
  .form { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-3) var(--space-4); }
  .wide { grid-column: 1 / -1; }
  .with-vars { display: flex; gap: var(--space-2); align-items: flex-start; }
  .vars { width: 64px; flex: none; font-family: var(--font-mono); padding: var(--space-2); }
  .kv { display: flex; flex-direction: column; gap: var(--space-2); align-items: flex-start; }
  .kv-row { display: grid; grid-template-columns: 1fr 1.5fr auto; gap: var(--space-2); width: 100%; }
</style>
