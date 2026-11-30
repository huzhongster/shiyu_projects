<script setup lang="ts">
/**
 * 驾驶舱「口径说明」区：把窗口、数据锚点、各域口径和降级信息集中展示。
 *
 * 只复述后端字段，不在页面上重新定义指标。
 */
import type { DtBoard, PlanBoard, ProdAnchor, ProdWindow } from '@/api/production'
import type { QualityOpsOverview } from '@/api/qualityOps'
import type { OeeReadiness } from '@/api/oee'
import type { InspectOverview } from '@/api/inspect'

defineProps<{
  plan: PlanBoard | null
  downtime: DtBoard | null
  quality: QualityOpsOverview | null
  oee: OeeReadiness | null
  inspect: InspectOverview | null
  anchor: ProdAnchor | null
  window: ProdWindow | null
  errors: Record<string, string>
}>()

const hasItems = (items?: unknown[]) => !!items?.length
</script>

<template>
  <div class="cockpit-caliber">
    <section class="cockpit-caliber__card">
      <h4>时间窗口</h4>
      <dl>
        <div><dt>开始</dt><dd>{{ window?.start || '—' }}</dd></div>
        <div><dt>结束</dt><dd>{{ window?.stop || '—' }}</dd></div>
        <div><dt>锚点</dt><dd>{{ anchor?.at || '—' }}</dd></div>
        <div><dt>滞后</dt><dd>{{ anchor?.lag_text || '—' }}</dd></div>
      </dl>
    </section>

    <section class="cockpit-caliber__card">
      <h4>计划口径</h4>
      <p>主 KPI 只统计 Pack（OrderType=4）；工位计划量是按工单计划量派生的，不是库内独立字段。欠产拆分是加权归集，不是因果归因。</p>
    </section>

    <section class="cockpit-caliber__card">
      <h4>停机口径</h4>
      <p>非计划停机逐条累加用于 Pareto；合并停机是区间并集，与 OEE 可用率对齐。两者不能混用。计划/非计划是报警码的声明分类，不是设备实测状态。</p>
      <p v-if="downtime?.dataSources?.available === false" class="cockpit-caliber__warn">
        当前报警源为空：{{ downtime.dataSources.note || '停机指标显示 —。' }}
      </p>
    </section>

    <section class="cockpit-caliber__card">
      <h4>质量口径</h4>
      <p>EOL 首测/最终按包判定；拧紧点级和包级合格率分母不同；焊接 Result=0/NULL 是 unknown；涂胶 Result=1=OK、2=NG、0/NULL=unknown。涂胶规格限错配不是 NG 判定。</p>
      <p v-if="quality?.quality?.empty" class="cockpit-caliber__warn">当前质量窗口内 EOL / 拧紧无记录。</p>
    </section>

    <section class="cockpit-caliber__card">
      <h4>OEE 口径</h4>
      <p>当前为单设备 OEE，不是整线 OEE。报警源为空时可用率来自工序间隔推断；性能率使用 30 天 P5 理想节拍；生命周期 Result=2 表示完成，不是 NG。</p>
      <p v-if="oee?.oee?.proxy" class="cockpit-caliber__warn">
        当前 OEE 是代理值：{{ oee.oee.proxyReason || '部分要素为推断。' }}
      </p>
    </section>

    <section class="cockpit-caliber__card">
      <h4>巡检口径</h4>
      <p>巡检是 SQLite 中的检查发现，固定 24h/7d 窗口，不是 MES 设备报警。严格待处理数量取 byStatus.待处理，不把已确认/已派单算作待处理。</p>
      <p v-if="!inspect" class="cockpit-caliber__warn">巡检概览暂不可用。</p>
    </section>

    <section class="cockpit-caliber__card cockpit-caliber__wide">
      <h4>降级与提示</h4>
      <ul v-if="Object.values(errors).some(Boolean)" class="cockpit-caliber__list">
        <li v-for="(message, key) in errors" :key="key">
          <span>{{ key }}</span>{{ message }}
        </li>
      </ul>
      <ul v-else-if="hasItems(plan?.degraded) || hasItems(downtime?.degraded)" class="cockpit-caliber__list">
        <li v-for="item in [...(plan?.degraded || []), ...(downtime?.degraded || [])]" :key="`${item.section}-${item.message}`">
          <span>{{ item.section }}</span>{{ item.message }}
        </li>
      </ul>
      <p v-else>本次请求没有记录降级区块。</p>

      <div v-if="plan?.caveats?.length || downtime?.caveats?.length" class="cockpit-caliber__caveats">
        <span v-for="item in [...(plan?.caveats || []), ...(downtime?.caveats || [])]" :key="item">
          {{ item }}
        </span>
      </div>
    </section>
  </div>
</template>

<style scoped lang="scss">
.cockpit-caliber {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  min-width: 0;
}

.cockpit-caliber__card {
  min-width: 0;
  padding: 10px 12px;
  border: 1px solid #e6edf5;
  border-radius: 7px;
  background: #fbfdff;

  h4 {
    margin: 0 0 6px;
    color: #334252;
    font-size: 12px;
    font-weight: 600;
  }

  p {
    margin: 0;
    color: #6b7785;
    font-size: 11px;
    line-height: 1.7;
  }
}

.cockpit-caliber__wide {
  grid-column: 1 / -1;
}

.cockpit-caliber__card dl {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 5px 12px;
  margin: 0;

  div {
    min-width: 0;
  }

  dt {
    color: #9aa4ad;
    font-size: 10px;
  }

  dd {
    margin: 1px 0 0;
    color: #465565;
    font-family: var(--font-num, monospace);
    font-size: 11px;
    word-break: break-all;
  }
}

.cockpit-caliber__warn {
  margin-top: 5px !important;
  color: #a66c0a !important;
}

.cockpit-caliber__list {
  margin: 0;
  padding: 0;
  list-style: none;

  li {
    padding: 4px 0;
    border-top: 1px dashed #edf1f5;
    color: #6b7785;
    font-size: 11px;
    line-height: 1.5;

    &:first-child {
      border-top: 0;
    }
  }

  span {
    display: inline-block;
    min-width: 78px;
    margin-right: 8px;
    color: #b74235;
    font-family: var(--font-num, monospace);
  }
}

.cockpit-caliber__caveats {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  margin-top: 8px;

  span {
    padding: 2px 7px;
    border: 1px solid #f1dfb4;
    border-radius: 999px;
    background: #fffaf0;
    color: #916b13;
    font-size: 10px;
  }
}

@media (max-width: 900px) {
  .cockpit-caliber {
    grid-template-columns: minmax(0, 1fr);
  }

  .cockpit-caliber__wide {
    grid-column: auto;
  }
}
</style>
