<template>
  <div class="panel mb14">
    <div class="panel-title panel-title--bar">{{ t('区块链存证中心') }}</div>
    <div class="desc-box">
      {{ t('业务操作（整改工单、巡检结果、SPC 判异、供应商预警、时序异常、质量报告、追溯链路等）完成后会自动计算内容哈希并提交上链；下方可查询完整上链历史、查看存证快照并执行回链校验与补链。') }}
    </div>
  </div>
  <EvidenceLedger />
</template>

<script setup>
import { useLocale } from '@/i18n';
import EvidenceLedger from '@/components/evidence/EvidenceLedger.vue';

const { t } = useLocale();
</script>
