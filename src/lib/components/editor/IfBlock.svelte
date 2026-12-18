<script lang="ts">
  import Block from './Block.svelte';
  import ConditionGroup from './ConditionGroup.svelte';
  import type { CondGroup, Variable } from '../../editor/model';
  import { t } from '../../i18n/index.svelte';

  let { group, vars }: { group: CondGroup; vars: Variable[] } = $props();
</script>

<Block kind="if" label={t('editor.if')} hint={t('editor.if_hint')}>
  <ConditionGroup {group} {vars} />
</Block>
