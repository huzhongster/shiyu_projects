<script setup lang="ts">
/**
 * 瓶颈工位判定 + 不均衡度。
 *
 * `chain[]` 是后端写好的三段推理，**原样按顺序渲染**（不重排、不截断），
 * 因为它是「为什么认定这个工位是瓶颈」的完整论证：结论 → 机制 → 量化差距。
 *
 * `lossEstimatePacks` 必须连着 `note` 一起展示：它是「按最快工位节拍折算的
 * 理论产能上限差」，不是可挽回量。只显示 176 包会让人以为关掉瓶颈就能多产 176 包。
 */
import { computed } from 'vue'
import type { PlanBottleneck } from '@/api/production'
import { decimalText, numberText, ratioText } from '@/config/production'

const props = defineProps<{
  bottleneck: PlanBottleneck | null
  loading?: boolean
}>()

const hasData = computed(() => !!props.bottleneck?.station)

/** 不均衡度分档：≥10% 红、≥5% 黄，其余中性。 */
const imbalanceTone = computed(() => {
  const value = props.bottleneck?.imbalance
  if (typeof value !== 'number') return ''
  if (value >= 0.1) return 'bad'
  if (value >= 0.05) return 'warn'
  return ''
})
</script>

<template>
  <section v-loading="loading" class="prod-panel bottleneck-panel">
    <div class="prod-panel__head">
      <div>
        <h3>瓶颈工位</h3>
        <p>按实测节拍（ΣCycleSeconds ÷ 包数）取最慢工位，跨工位不均衡度越大越说明线体被单站钉住</p>
      </div>
    </div>

    <template v-if="hasData">
      <div class="bn-hero">
        <div class="bn-hero-main">
          <span class="mono bn-code">{{ bottleneck!.station }}</span>
          <span class="bn-name">{{ bottleneck!.stationName || '—' }}</span>
        </div>
        <div class="bn-hero-takt">
          <span class="mono">{{ decimalText(bottleneck!.taktSeconds) }}</span>
          <span class="prod-unit">s/包</span>
        </div>
      </div>

      <div class="bn-stats">
        <div>
          <span class="bn-label">最快工位</span>
          <span class="mono">{{ bottleneck!.fastestStation || '—' }}</span>
          <span class="muted"> · {{ decimalText(bottleneck!.fastestTaktSeconds) }} s/包</span>
        </div>
        <div>
          <span class="bn-label">不均衡度</span>
          <span class="mono" :class="imbalanceTone">{{ ratioText(bottleneck!.imbalance) }}</span>
        </div>
        <div>
          <span class="bn-label">折算产能上限差</span>
          <span class="mono">{{ numberText(bottleneck!.lossEstimatePacks) }}</span>
          <span class="prod-unit">包</span>
        </div>
      </div>

      <ol class="bn-chain">
        <li v-for="(line, index) in bottleneck!.chain" :key="index">{{ line }}</li>
      </ol>

      <p v-if="bottleneck!.note" class="bn-note">{{ bottleneck!.note }}</p>
    </template>

    <div v-else class="prod-empty">所选窗口内没有足够的工位节拍数据</div>
  </section>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

.bn-hero {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border-radius: 5px;
  background: linear-gradient(90deg, rgb(47 111 159 / 8%), rgb(47 111 159 / 2%));
}

.bn-hero-main {
  min-width: 0;
}

.bn-code {
  font-size: 18px;
  font-weight: 700;
  color: #1f2d3d;
}

.bn-name {
  margin-left: 8px;
  font-size: 13px;
  color: #6b7785;
}

.bn-hero-takt {
  flex: none;
  font-size: 20px;
  font-weight: 700;
  color: #2f6f9f;

  .prod-unit {
    font-size: 12px;
  }
}

.bn-stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
  gap: 8px;
  margin-top: 10px;

  > div {
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 6px 8px;
    border: 1px solid #eef2f7;
    border-radius: 4px;
    font-size: 12px;
  }
}

.bn-label {
  font-size: 11px;
  color: #9aa4ad;
}

.bn-chain {
  margin: 10px 0 0;
  padding-left: 18px;
  font-size: 12px;
  line-height: 1.85;
  color: #44505c;

  li::marker {
    color: #2f6f9f;
    font-weight: 700;
  }
}

.bn-note {
  margin: 8px 0 0;
  font-size: 11px;
  line-height: 1.6;
  color: #9aa4ad;
}

.bad {
  color: #c0392b;
}

.warn {
  color: #c05621;
}
</style>
