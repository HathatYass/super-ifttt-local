<script lang="ts">
  let { checked = $bindable(false), label, disabled = false, onchange }: {
    checked?: boolean; label: string; disabled?: boolean; onchange?: (v: boolean) => void;
  } = $props();
</script>

<button
  type="button" role="switch" aria-checked={checked} aria-label={label} class="toggle" class:on={checked} {disabled}
  onclick={(e) => { e.stopPropagation(); checked = !checked; onchange?.(checked); }}
><span class="knob"></span></button>

<style>
  .toggle {
    position: relative; flex: none; width: 36px; height: 20px; padding: 0; cursor: pointer;
    background: var(--bg-secondary); border: var(--border-width) solid var(--border); border-radius: var(--radius);
    transition: background-color var(--duration) var(--ease);
  }
  .toggle.on { background: var(--accent-primary); border-color: var(--accent-secondary); }
  .knob {
    position: absolute; top: 50%; left: 2px; width: 14px; height: 14px; transform: translateY(-50%);
    background: var(--text-secondary); border-radius: var(--radius-sm);
    transition: left var(--duration) var(--ease);
  }
  .toggle.on .knob { left: calc(100% - 16px); background: var(--text-on-accent); }
  .toggle:disabled { opacity: 0.5; cursor: not-allowed; }
</style>
