<script setup lang="ts">
/**
 * 驾驶舱「设备与工位」区：OEE 三要素、损失树摘要和工位 Top8。
 *
 * OEE 接口当前是单设备口径，标题和脚注都明确写出设备号；代理值不写成实测。
 */
import { computed } from 'vue'
import type { PlanBoard } from '@/api/production'
import type { OeeElement, OeeReadiness } from '@/api/oee'
import { durationText, numberText, ratioText } from '@/config/production'

const props = defineProps<{
  plan: PlanBoard | null
  oee: OeeReadiness | null
  planLoading?: boolean
  oeeLoading?: boolean
}>()

const element = (id: string): OeeElement | undefined => (
  props.oee?.elements?.find((item) => item.id === id)
)

const elementValue = (item?: OeeElement): string => {
  if (!item) return '—'
  if (typeof item.value === 'number') return ratioText(item.value)
  if (typeof item.proxyValue === 'number') return ratioText(item.proxyValue)
  return '—'
}

const elementFoot = (item?: OeeElement): string => {
  if (!item) return '未取到'
  return item.status === 'ready' && typeof item.value === 'number'
    ? item.statusText
    : `${item.statusText}${typeof item.proxyValue === 'number' ? ' · 推断值' : ''}`
}

const stations = computed(() => (
  [...(props.plan?.stations || [])]
    .sort((a, b) => (b.actualPacks || 0) - (a.actualPacks || 0))
    .slice(0, 8)
))

const lossNodes = computed(() => (
  (props.oee?.lossTree?.nodes || []).filter((item) => item.quantified).slice(0, 6)
))
</script>

<template>
  <div class="cockpit-equipment">
    <section class="prod-panel cockpit-oee">
      <div class="prod-panel__head">
        <div>
          <h3>OEE 三要素</h3>
          <p>单设备口径 · {{ oee?.device || '未指定设备' }}；代理/推断值会明确标注</p>
        </div>
        <el-tag v-if="oee?.oee?.proxy" size="small" type="warning" effect="plain">
          代理 OEE
        </el-tag>
        <el-tag v-else-if="oee?.oee?.allowed" size="small" type="success" effect="plain">
          实测门禁通过
        </el-tag>
      </div>

      <div class="cockpit-oee__hero">
        <div>
          <span class="cockpit-oee__label">设备 OEE</span>
          <strong>{{ oee?.oee?.allowed ? ratioText(oee.oee.value) : '—' }}</strong>
          <small v-if="oee?.oee?.proxyReason">{{ oee.oee.proxyReason }}</small>
        </div>
        <div class="cockpit-oee__gate">
          <span>实测要素 {{ oee?.oee?.elementsMeasured ?? '—' }} / {{ oee?.oee?.elementsTotal ?? '—' }}</span>
          <span v-if="oee?.oee?.elementsProxied">代理 {{ oee.oee.elementsProxied }} 项</span>
          <span v-if="oee?.oee?.blockers?.length">门禁阻塞 {{ oee.oee.blockers.length }} 项</span>
        </div>
      </div>

      <div class="cockpit-oee__elements">
        <article v-for="item in [
          { id: 'oee.availability', label: '可用率' },
          { id: 'oee.performance', label: '性能率' },
          { id: 'oee.quality', label: '质量率' },
        ]" :key="item.id">
          <span>{{ item.label }}</span>
          <strong>{{ elementValue(element(item.id)) }}</strong>
          <small>{{ elementFoot(element(item.id)) }}</small>
        </article>
      </div>

      <div v-if="oeeLoading" class="prod-empty">正在读取 OEE…</div>
      <div v-else-if="!oee" class="prod-empty">当前窗口没有 OEE 数据</div>
    </section>

    <section class="prod-panel cockpit-loss">
      <div class="prod-panel__head">
        <div>
          <h3>损失树摘要</h3>
          <p>只展示后端已量化的节点；未量化/未归因不补 0</p>
        </div>
        <span class="muted">{{ oee?.lossTree?.quantifiedCount ?? '—' }} / {{ oee?.lossTree?.nodes?.length ?? '—' }} 已量化</span>
      </div>
      <ul v-if="lossNodes.length" class="cockpit-loss__list">
        <li v-for="node in lossNodes" :key="node.code">
          <div>
            <span class="mono">{{ node.no }}</span>
            <strong>{{ node.name }}</strong>
          </div>
          <span>{{ node.text || durationText(node.sec) }}</span>
          <small v-if="node.reason">{{ node.reason }}</small>
        </li>
      </ul>
      <el-empty
        v-else
        :image-size="44"
        :description="oeeLoading ? '正在读取损失树…' : '当前窗口没有可量化损失节点'"
      />
    </section>

    <section class="prod-panel cockpit-stations">
      <div class="prod-panel__head">
        <div>
          <h3>工位 Top8</h3>
          <p>按实际加工包数排序；工位计划量是派生量，差额不可直接当作欠产</p>
        </div>
        <span class="muted">共 {{ plan?.stations?.length ?? '—' }} 个工位</span>
      </div>
      <el-table
        v-if="stations.length"
        :data="stations"
        size="small"
        max-height="300"
        empty-text="当前窗口没有工位记录"
      >
        <el-table-column prop="station" label="工位" width="92">
          <template #default="{ row }">
            <span class="mono">{{ row.station }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="stationName" label="名称" min-width="110" show-overflow-tooltip />
        <el-table-column prop="actualPacks" label="实际加工" width="86" align="right" />
        <el-table-column label="节拍" width="88" align="right">
          <template #default="{ row }">
            {{ durationText(row.taktSeconds) }}
          </template>
        </el-table-column>
        <el-table-column label="派生计划量" width="96" align="right">
          <template #default="{ row }">
            {{ numberText(row.planQty) }}
          </template>
        </el-table-column>
        <el-table-column label="非计划停机" width="96" align="right">
          <template #default="{ row }">
            {{ durationText(row.unplannedDownSec) }}
          </template>
        </el-table-column>
        <el-table-column label="NG 率" width="76" align="right">
          <template #default="{ row }">
            {{ ratioText(row.ngRate) }}
          </template>
        </el-table-column>
      </el-table>
      <el-empty
        v-else
        :image-size="44"
        :description="planLoading ? '正在读取工位…' : '当前窗口没有工位记录'"
      />
    </section>
  </div>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

.cockpit-equipment {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}

.cockpit-oee__hero {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border: 1px solid #e3edf7;
  border-radius: 7px;
  background: #f7fbff;
}

.cockpit-oee__label {
  display: block;
  color: #7a8794;
  font-size: 11px;
}

.cockpit-oee__hero strong {
  display: block;
  margin-top: 2px;
  color: #1f2d3d;
  font-family: var(--font-num, monospace);
  font-size: 30px;
  line-height: 1.2;
}

.cockpit-oee__hero small {
  display: block;
  margin-top: 3px;
  color: #8a96a3;
  font-size: 10px;
}

.cockpit-oee__gate {
  display: flex;
  flex-direction: column;
  gap: 3px;
  color: #7a8794;
  font-size: 11px;
  text-align: right;
}

.cockpit-oee__elements {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
  margin-top: 10px;

  article {
    padding: 8px 10px;
    border: 1px solid #e6edf5;
    border-radius: 6px;
    background: #fff;
  }

  span {
    display: block;
    color: #8a96a3;
    font-size: 10px;
  }

  strong {
    display: block;
    margin-top: 2px;
    color: #1f2d3d;
    font-family: var(--font-num, monospace);
    font-size: 17px;
  }

  small {
    display: block;
    margin-top: 2px;
    color: #9aa4ad;
    font-size: 10px;
  }
}

.cockpit-loss__list {
  margin: 0;
  padding: 0;
  list-style: none;

  li {
    display: grid;
    grid-template-columns: minmax(130px, 1fr) auto;
    gap: 2px 12px;
    padding: 7px 0;
    border-top: 1px dashed #edf1f5;

    &:first-child {
      border-top: 0;
      padding-top: 0;
    }
  }

  div {
    display: flex;
    align-items: center;
    gap: 7px;
  }

  strong {
    color: #334252;
    font-size: 12px;
    font-weight: 500;
  }

  span {
    color: #5e6c7a;
    font-size: 11px;
    text-align: right;
  }

  small {
    grid-column: 1 / -1;
    color: #9aa4ad;
    font-size: 10px;
  }
}

@media (max-width: 1100px) {
  .cockpit-oee__elements {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 720px) {
  .cockpit-oee__hero {
    align-items: flex-start;
    flex-direction: column;
  }

  .cockpit-oee__gate {
    text-align: left;
  }

  .cockpit-oee__elements {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
