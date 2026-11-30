<template>
  <div class="qa-page">
    <header class="qa-head">
      <div>
        <h2>质量运营</h2>
        <p>EOL 终检 · 拧紧一次合格 · 焊接参数-质量 · 涂胶工艺窗口</p>
      </div>
      <div class="qa-filter">
        <el-select v-model="windowKey" class="qa-window" @change="reload">
          <el-option label="近 30 天" value="-30d" />
          <el-option label="近 14 天" value="-14d" />
          <el-option label="近 7 天" value="-7d" />
          <el-option label="自定义" value="custom" />
        </el-select>
        <el-date-picker
          v-if="windowKey === 'custom'"
          v-model="customRange"
          type="datetimerange"
          value-format="YYYY-MM-DD HH:mm:ss"
          start-placeholder="开始"
          end-placeholder="结束"
          class="qa-range"
          @change="reload"
        />
        <el-button :loading="loading" @click="reload">刷新</el-button>
      </div>
    </header>

    <el-alert
      v-if="error"
      type="error"
      :title="error"
      :closable="false"
      show-icon
      class="qa-alert"
    />

    <el-tabs v-model="activeTab" class="qa-tabs" @tab-change="onTabChange">
      <!-- ==================== EOL ==================== -->
      <el-tab-pane label="EOL 终检" name="eol">
        <div v-loading="loading && activeTab === 'eol'" class="qa-body">
          <el-alert
            v-if="eol?.quality.empty"
            type="info"
            :closable="false"
            show-icon
            title="窗口内没有 EOL 测试记录"
            description="空数据源不等于 0 不良；请先确认时间窗与 Pack_TestEOL 采集。"
          />
          <div class="qa-subfilter">
            <el-input v-model="eolProduct" clearable placeholder="产品，如 3EV915069B" class="qa-filter-input" @keyup.enter="applyEolFilter" />
            <el-input v-model="eolWorkOrder" clearable placeholder="工单，如 GD26103000008" class="qa-filter-input" @keyup.enter="applyEolFilter" />
            <el-button @click="applyEolFilter">筛选</el-button>
          </div>
          <div v-if="eol && !eol.quality.empty" class="qa-kpis">
            <HxKpi label="首测 FPY" :value="pct(eol.kpis.fpy)" foot="首条测试 OK / 有测试包" tip="首测=同包窗口内第一条测试" />
            <HxKpi label="最终良率" :value="pct(eol.kpis.finalYield)" foot="末条测试 OK / 有测试包" tone="good" />
            <HxKpi label="复测率" :value="pct(eol.kpis.retestRate)" :foot="`${num(eol.kpis.retestPacks)} 个包复测`" tone="warn" />
            <HxKpi label="首测 NG 包" :value="num(eol.kpis.firstNg)" :foot="`共 ${num(eol.kpis.packs)} 包`" tone="bad" />
            <HxKpi label="最终 NG 包" :value="num(eol.kpis.finalNg)" :foot="`NG 测试记录 ${num(eol.kpis.ngTests)}`" tone="bad" />
          </div>

          <div v-if="eol && !eol.quality.empty" class="qa-grid qa-grid--2">
            <section class="qa-panel">
              <div class="qa-panel__head">
                <h3>首测 / 最终趋势</h3>
                <span>按测试完成日</span>
              </div>
              <HxChart :option="eolTrendOption" :height="280" />
            </section>
            <section class="qa-panel">
              <div class="qa-panel__head">
                <h3>NG 测试项 Top 20</h3>
                <span>TestDetail JSON 解析</span>
              </div>
              <el-table :data="eol.ngByProgram" size="small" max-height="280" border>
                <el-table-column prop="program" label="测试项" min-width="170" show-overflow-tooltip />
                <el-table-column prop="description" label="描述" min-width="150" show-overflow-tooltip />
                <el-table-column prop="count" label="NG 次数" width="90" align="right" />
                <el-table-column prop="packs" label="涉及包" width="80" align="right" />
              </el-table>
            </section>
          </div>

          <div v-if="eol && !eol.quality.empty" class="qa-grid qa-grid--2">
            <section class="qa-panel">
              <div class="qa-panel__head">
                <h3>NG 工单 / 产品</h3>
                <span>按 NG 测试记录归集</span>
              </div>
              <div class="qa-split">
                <div>
                  <h4>工单</h4>
                  <el-table :data="eol.ngByWorkOrder" size="small" max-height="240" border>
                    <el-table-column prop="key" label="工单" min-width="120" show-overflow-tooltip />
                    <el-table-column prop="tests" label="NG" width="70" align="right" />
                    <el-table-column prop="packs" label="包" width="60" align="right" />
                  </el-table>
                </div>
                <div>
                  <h4>产品</h4>
                  <el-table :data="eol.ngByProduct" size="small" max-height="240" border>
                    <el-table-column prop="key" label="产品" min-width="90" />
                    <el-table-column prop="tests" label="NG" width="70" align="right" />
                    <el-table-column prop="packs" label="包" width="60" align="right" />
                  </el-table>
                </div>
              </div>
            </section>
            <section class="qa-panel">
              <div class="qa-panel__head">
                <h3>最近 NG 包</h3>
                <span>复测恢复 {{ eol.recovery.firstNgToOk }} 包</span>
              </div>
              <el-table :data="eol.recentNg" size="small" max-height="300" border>
                <el-table-column prop="packCode" label="电池包" min-width="190" show-overflow-tooltip />
                <el-table-column prop="endTime" label="测试时间" width="145" />
                <el-table-column prop="workOrder" label="工单" width="105" show-overflow-tooltip />
                <el-table-column label="失败项" min-width="180">
                  <template #default="{ row }">
                    <span class="qa-fail">{{ (row.failedPrograms || []).join('、') || '—' }}</span>
                  </template>
                </el-table-column>
              </el-table>
            </section>
          </div>

          <p v-if="eol && !eol.quality.empty" class="qa-note">{{ eol.quality.note }}</p>
        </div>
      </el-tab-pane>

      <!-- ==================== 拧紧 ==================== -->
      <el-tab-pane label="拧紧质量" name="screw">
        <div v-loading="loading && activeTab === 'screw'" class="qa-body">
          <el-alert
            v-if="screw?.quality.empty"
            type="info"
            :closable="false"
            show-icon
            title="窗口内没有拧紧记录"
            description="空数据源不等于 0 个 NG 点；请先确认时间窗与 Pack_BatteryScrew 采集。"
          />
          <div v-if="screw && !screw.quality.empty" class="qa-kpis">
            <HxKpi label="点级首测合格率" :value="pct(screw.kpis.pointFirstPass)" :foot="`${num(screw.kpis.points)} 个拧紧点`" />
            <HxKpi label="点级最终合格率" :value="pct(screw.kpis.pointFinalPass)" foot="按包+拧紧点取末次" tone="good" />
            <HxKpi label="首轮无 NG 的包" :value="pct(screw.kpis.packFirstPass)" :foot="`${num(screw.kpis.firstNgPacks)} 包首轮出现 NG`" tone="warn" />
            <HxKpi label="首测 NG 点" :value="num(screw.kpis.firstNgPoints)" :foot="`原始 NG 记录 ${num(screw.kpis.ngRows)}`" tone="bad" />
            <HxKpi label="覆盖包 / 位置" :value="`${num(screw.kpis.packs)} / ${num(screw.kpis.positions)}`" foot="包 / 拧紧位置" />
          </div>

          <div v-if="screw && !screw.quality.empty" class="qa-grid qa-grid--2">
            <section class="qa-panel">
              <div class="qa-panel__head">
                <h3>工位首测 NG Pareto</h3>
                <span>按包+拧紧点取第一次</span>
              </div>
              <el-table :data="screw.byStation" size="small" max-height="300" border>
                <el-table-column prop="station" label="工位" width="100" />
                <el-table-column prop="points" label="拧紧点" width="90" align="right" />
                <el-table-column prop="ngPoints" label="首测 NG" width="95" align="right" />
                <el-table-column prop="ngPacks" label="涉及包" width="85" align="right" />
              </el-table>
            </section>
            <section class="qa-panel">
              <div class="qa-panel__head">
                <h3>重试分布</h3>
                <span>同一包+拧紧点的执行次数</span>
              </div>
              <HxChart :option="screwRetryOption" :height="280" />
            </section>
          </div>

          <div v-if="screw && !screw.quality.empty" class="qa-grid qa-grid--2">
            <section class="qa-panel">
              <div class="qa-panel__head">
                <h3>高 NG 拧紧位置</h3>
                <span>Top 20</span>
              </div>
              <el-table :data="screw.byPosition" size="small" max-height="320" border>
                <el-table-column prop="station" label="工位" width="90" />
                <el-table-column prop="position" label="位置" width="70" align="right" />
                <el-table-column prop="processName" label="工序" min-width="190" show-overflow-tooltip />
                <el-table-column prop="points" label="点" width="65" align="right" />
                <el-table-column prop="ngPoints" label="NG" width="60" align="right" />
              </el-table>
            </section>
            <section class="qa-panel">
              <div class="qa-panel__head">
                <h3>首测扭矩 / 角度</h3>
                <span>仅首测记录</span>
              </div>
              <div class="qa-stat-grid">
                <div v-for="(item, key) in screw.parameterStats" :key="key" class="qa-stat">
                  <h4>{{ key === 'ok' ? '首测 OK' : '首测 NG' }}</h4>
                  <p>样本 <b>{{ num(item.n) }}</b></p>
                  <p>扭矩均值 <b>{{ fixed(item.torque.avg) }}</b> N·m</p>
                  <p>角度均值 <b>{{ fixed(item.angle.avg) }}</b> °</p>
                </div>
              </div>
              <p class="qa-note">{{ screw.quality.note }}</p>
            </section>
          </div>
        </div>
      </el-tab-pane>

      <!-- ==================== 焊接 ==================== -->
      <el-tab-pane label="焊接质量" name="welding">
        <div v-loading="loading && activeTab === 'welding'" class="qa-body">
          <el-alert
            v-if="welding?.quality.empty"
            type="info"
            :closable="false"
            show-icon
            title="窗口内没有焊接检测记录"
            description="空数据源不等于 0 个 NG 焊点；请先确认时间窗与 Pack_WeldingTest 采集。"
          />
          <div v-if="welding && !welding.quality.empty" class="qa-kpis">
            <HxKpi label="检测点 NG 率" :value="pct(welding.kpis.pointNgRate)" :foot="`${num(welding.kpis.tests)} 条检测`" tone="bad" />
            <HxKpi label="最终 NG 包率" :value="pct(welding.kpis.finalNgPackRate)" :foot="`${num(welding.kpis.finalNgPacks)} 包`" tone="bad" />
            <HxKpi label="未判定记录" :value="num(welding.kpis.unknown)" foot="Result=0，不并入 OK" tone="warn" />
            <HxKpi label="参数覆盖包" :value="num(welding.coverage.joinedPacks)" :foot="`检测包 ${num(welding.coverage.testPacks)}`" />
            <HxKpi label="NG 焊点" :value="num(welding.kpis.finalNgPoints)" :foot="`首测 NG 点 ${num(welding.kpis.firstNgPoints)}`" />
          </div>

          <div v-if="welding && !welding.quality.empty" class="qa-grid qa-grid--2">
            <section class="qa-panel">
              <div class="qa-panel__head">
                <h3>参数对比</h3>
                <span>按包均值；OK vs NG</span>
              </div>
              <el-table :data="weldParamRows" size="small" border>
                <el-table-column prop="label" label="参数" width="120" />
                <el-table-column label="OK 均值" width="100" align="right">
                  <template #default="{ row }">{{ fixed(row.okMean) }}</template>
                </el-table-column>
                <el-table-column label="NG 均值" width="100" align="right">
                  <template #default="{ row }">{{ fixed(row.ngMean) }}</template>
                </el-table-column>
                <el-table-column label="OK 样本" width="80" align="right">
                  <template #default="{ row }">{{ row.okN }}</template>
                </el-table-column>
                <el-table-column label="NG 样本" width="80" align="right">
                  <template #default="{ row }">{{ row.ngN }}</template>
                </el-table-column>
              </el-table>
            </section>
            <section class="qa-panel">
              <div class="qa-panel__head">
                <h3>参数分箱 NG 率</h3>
                <el-select v-model="weldParam" size="small" class="qa-mini-select">
                  <el-option v-for="(item, key) in welding.parameterStats" :key="key" :label="item.label" :value="key" />
                </el-select>
              </div>
              <HxChart :option="weldBinOption" :height="280" />
            </section>
          </div>

          <section v-if="welding && !welding.quality.empty" class="qa-panel">
            <div class="qa-panel__head">
              <h3>高风险 NG 包</h3>
              <span>{{ welding.coverage.note }}</span>
            </div>
            <el-table :data="welding.riskPacks" size="small" max-height="300" border>
              <el-table-column prop="packCode" label="电池包" min-width="190" show-overflow-tooltip />
              <el-table-column prop="finalNgPoints" label="末次 NG 点" width="100" align="right" />
              <el-table-column prop="points" label="焊点" width="70" align="right" />
              <el-table-column label="功率" width="90" align="right">
                <template #default="{ row }">{{ fixed(row.outerPower, 1) }}</template>
              </el-table-column>
              <el-table-column label="离焦" width="90" align="right">
                <template #default="{ row }">{{ fixed(row.defocus, 1) }}</template>
              </el-table-column>
              <el-table-column label="速度" width="90" align="right">
                <template #default="{ row }">{{ fixed(row.speed, 1) }}</template>
              </el-table-column>
              <el-table-column label="保护气" width="90" align="right">
                <template #default="{ row }">{{ fixed(row.gasFlow, 2) }}</template>
              </el-table-column>
            </el-table>
          </section>
          <p v-if="welding && !welding.quality.empty" class="qa-note">{{ welding.quality.note }}</p>
        </div>
      </el-tab-pane>

      <!-- ==================== 涂胶 ==================== -->
      <el-tab-pane label="涂胶窗口" name="glue">
        <div v-loading="loading && activeTab === 'glue'" class="qa-body">
          <el-alert
            v-if="glue?.quality.empty"
            type="info"
            :closable="false"
            show-icon
            title="窗口内没有涂胶记录"
            description="空数据源不等于 0 条 NG；请先确认时间窗与 Pack_GlueData 采集。"
          />
          <div v-if="glue && !glue.quality.empty" class="qa-kpis">
            <HxKpi label="涂胶记录" :value="num(glue.kpis.rows)" :foot="`${num(glue.kpis.packs)} 包`" />
            <HxKpi label="Result NG 率" :value="pct(glue.kpis.ngRate)" :foot="`${num(glue.kpis.ng)} 条 NG`" tone="warn" />
            <HxKpi label="规格限状态" :value="glue.specMismatch ? '需校准' : '可用'" :foot="glue.specMismatch ? '旧限值与真实量纲不一致' : '按当前限值显示'" :tone="glue.specMismatch ? 'bad' : 'good'" />
          </div>

          <el-alert
            v-if="glue?.specMismatch"
            type="warning"
            show-icon
            :closable="false"
            title="涂胶规格限与真实数据不匹配"
            description="旧 spec_limits 的 GlueVolume/GlueWidth/GlueRatio 限值与当前库量纲不一致，页面只展示参数分布与越界占比，不直接判 NG。请先用 Pack_StationParamInfo 或工艺卡校准。"
          />

          <div v-if="glue && !glue.quality.empty" class="qa-grid qa-grid--2">
            <section class="qa-panel">
              <div class="qa-panel__head">
                <h3>参数分布</h3>
                <span>全窗口聚合</span>
              </div>
              <el-table :data="glueParamRows" size="small" border>
                <el-table-column prop="label" label="参数" width="110" />
                <el-table-column label="均值" width="90" align="right"><template #default="{ row }">{{ fixed(row.avg, 3) }}</template></el-table-column>
                <el-table-column label="最小" width="90" align="right"><template #default="{ row }">{{ fixed(row.min, 3) }}</template></el-table-column>
                <el-table-column label="最大" width="90" align="right"><template #default="{ row }">{{ fixed(row.max, 3) }}</template></el-table-column>
                <el-table-column prop="unit" label="单位" width="70" />
              </el-table>
            </section>
            <section class="qa-panel">
              <div class="qa-panel__head">
                <h3>工位分布</h3>
                <span>记录 / 包 / NG</span>
              </div>
              <el-table :data="glue.byStation" size="small" border>
                <el-table-column prop="station" label="工位" width="100" />
                <el-table-column prop="rows" label="记录" width="90" align="right" />
                <el-table-column prop="packs" label="包" width="80" align="right" />
                <el-table-column prop="ng" label="NG" width="70" align="right" />
                <el-table-column label="胶量均值" width="100" align="right"><template #default="{ row }">{{ fixed(row.volumeAvg, 2) }}</template></el-table-column>
                <el-table-column label="胶宽均值" width="100" align="right"><template #default="{ row }">{{ fixed(row.widthAvg, 2) }}</template></el-table-column>
              </el-table>
            </section>
          </div>

          <section v-if="glue && !glue.quality.empty" class="qa-panel">
            <div class="qa-panel__head">
              <h3>规格限检查</h3>
              <span>只统计 Result=1 的记录；越界不等于 NG</span>
            </div>
            <el-table :data="glue.specChecks" size="small" border>
              <el-table-column prop="column" label="参数" width="120" />
              <el-table-column label="LSL / USL" width="150">
                <template #default="{ row }">{{ row.lsl ?? '—' }} / {{ row.usl ?? '—' }}</template>
              </el-table-column>
              <el-table-column prop="total" label="样本" width="80" align="right" />
              <el-table-column prop="outside" label="越界" width="80" align="right" />
              <el-table-column label="越界率" width="90" align="right">
                <template #default="{ row }">{{ pct(row.outsideRate) }}</template>
              </el-table-column>
              <el-table-column label="状态" width="90">
                <template #default="{ row }">
                  <el-tag size="small" :type="row.mismatch ? 'danger' : 'success'">
                    {{ row.mismatch ? '限值错配' : '可用' }}
                  </el-tag>
                </template>
              </el-table-column>
            </el-table>
            <p class="qa-note">{{ glue.quality.note }}</p>
          </section>
        </div>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import HxKpi from '@/components/ui/HxKpi.vue'
import HxChart from '@/components/ui/HxChart.vue'
import {
  getEolQuality,
  getGlueWindow,
  getScrewQuality,
  getWeldingQuality,
  type EolQuality,
  type GlueWindow,
  type QualityOpsQuery,
  type ScrewQuality,
  type WeldingQuality,
} from '@/api/qualityOps'

/** 质量运营：四个业务页签共用时间窗，数据全部来自后端结论。 */
const activeTab = ref('eol')
const loading = ref(false)
const error = ref('')
const windowKey = ref('-30d')
const customRange = ref<[string, string] | null>(null)

const eol = ref<EolQuality | null>(null)
const screw = ref<ScrewQuality | null>(null)
const welding = ref<WeldingQuality | null>(null)
const glue = ref<GlueWindow | null>(null)
const eolProduct = ref('')
const eolWorkOrder = ref('')
const weldParam = ref('outerPower')

const cache = new Map<string, any>()

const query = computed<QualityOpsQuery>(() => {
  if (windowKey.value === 'custom' && customRange.value) {
    return { window: '', start: customRange.value[0], stop: customRange.value[1] }
  }
  return { window: windowKey.value }
})

const paramsFor = (tab: string): QualityOpsQuery => {
  if (tab !== 'eol') return query.value
  return {
    ...query.value,
    product: eolProduct.value.trim() || undefined,
    work_order: eolWorkOrder.value.trim() || undefined,
  }
}

const cacheKey = (tab: string) => `${tab}|${JSON.stringify(paramsFor(tab))}`

const load = async (tab: string, force = false) => {
  const key = cacheKey(tab)
  if (!force && cache.has(key)) {
    if (tab === 'eol') eol.value = cache.get(key)
    if (tab === 'screw') screw.value = cache.get(key)
    if (tab === 'welding') welding.value = cache.get(key)
    if (tab === 'glue') glue.value = cache.get(key)
    return
  }
  loading.value = true
  error.value = ''
  try {
    if (tab === 'eol') {
      eol.value = await getEolQuality(paramsFor('eol'))
      cache.set(key, eol.value)
    }
    else if (tab === 'screw') {
      screw.value = await getScrewQuality(paramsFor('screw'))
      cache.set(key, screw.value)
    }
    else if (tab === 'welding') {
      welding.value = await getWeldingQuality(paramsFor('welding'))
      cache.set(key, welding.value)
    }
    else if (tab === 'glue') {
      glue.value = await getGlueWindow(paramsFor('glue'))
      cache.set(key, glue.value)
    }
  }
  catch (err: any) {
    error.value = err?.msg || err?.message || '质量运营接口调用失败'
  }
  finally {
    loading.value = false
  }
}

const onTabChange = (name: string | number) => {
  void load(String(name))
}

const reload = () => {
  cache.clear()
  void load(activeTab.value, true)
}

const applyEolFilter = () => {
  cache.clear()
  void load('eol', true)
}

const num = (value: number | null | undefined) => (
  value === null || value === undefined ? '—' : Number(value).toLocaleString('en-US')
)
const fixed = (value: number | null | undefined, digits = 2) => (
  value === null || value === undefined || !Number.isFinite(Number(value))
    ? '—'
    : Number(value).toFixed(digits)
)
const pct = (value: number | null | undefined) => (
  value === null || value === undefined ? '—' : `${(Number(value) * 100).toFixed(2)}%`
)

const eolTrendOption = computed(() => ({
  grid: { left: 52, right: 20, top: 42, bottom: 34 },
  tooltip: { trigger: 'axis' },
  legend: { top: 4, right: 4 },
  xAxis: {
    type: 'category',
    data: (eol.value?.trend || []).map((row) => row.date.slice(5)),
  },
  yAxis: {
    type: 'value',
    min: 0,
    max: 100,
    axisLabel: { formatter: '{value}%' },
  },
  series: [
    {
      name: '首测 FPY',
      type: 'line',
      smooth: true,
      data: (eol.value?.trend || []).map((row) => (row.fpy == null ? null : Number((row.fpy * 100).toFixed(2)))),
      color: '#409eff',
    },
    {
      name: '最终良率',
      type: 'line',
      smooth: true,
      data: (eol.value?.trend || []).map((row) => (row.finalYield == null ? null : Number((row.finalYield * 100).toFixed(2)))),
      color: '#67c23a',
    },
  ],
}))

const screwRetryOption = computed(() => ({
  grid: { left: 42, right: 16, top: 30, bottom: 34 },
  tooltip: { trigger: 'axis' },
  xAxis: {
    type: 'category',
    data: (screw.value?.retryDistribution || []).map((row) => `${row.attempts} 次`),
    name: '执行次数',
  },
  yAxis: { type: 'value', name: '拧紧点' },
  series: [{
    type: 'bar',
    barMaxWidth: 26,
    data: (screw.value?.retryDistribution || []).map((row) => row.points),
    itemStyle: { color: '#409eff', borderRadius: [3, 3, 0, 0] },
  }],
}))

const weldParamRows = computed(() =>
  Object.entries(welding.value?.parameterStats || {}).map(([key, item]) => ({
    key,
    label: item.label,
    okMean: item.ok.mean,
    ngMean: item.ng.mean,
    okN: item.ok.n,
    ngN: item.ng.n,
  })),
)

const weldBinOption = computed(() => {
  const item = welding.value?.parameterStats?.[weldParam.value]
  const bins = item?.bins || []
  return {
    grid: { left: 52, right: 20, top: 34, bottom: 50 },
    tooltip: { trigger: 'axis' },
    xAxis: {
      type: 'category',
      data: bins.map((row) => row.label),
      axisLabel: { rotate: 20, fontSize: 10 },
    },
    yAxis: { type: 'value', max: 100, axisLabel: { formatter: '{value}%' } },
    series: [{
      type: 'bar',
      barMaxWidth: 30,
      data: bins.map((row) => (row.ngRate == null ? null : Number((row.ngRate * 100).toFixed(2)))),
      itemStyle: { color: '#f56c6c', borderRadius: [3, 3, 0, 0] },
    }],
  }
})

const glueParamRows = computed(() =>
  Object.entries(glue.value?.parameters || {}).map(([, item]) => item),
)

onMounted(() => {
  void load('eol')
})
</script>

<style scoped lang="scss">
.qa-page {
  display: flex;
  flex-direction: column;
  gap: 12px;
  height: 100%;
  min-width: 0;
  min-height: 0;
  padding: 14px;
  overflow: hidden;
  background: #f4f7fb;
}

.qa-head {
  display: flex;
  flex: 0 0 auto;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;

  h2 { margin: 0 0 4px; font-size: 20px; color: #1f2d3d; }
  p { margin: 0; color: #6b7785; font-size: 13px; }
}

.qa-filter {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.qa-window { width: 120px; }
.qa-range { width: 380px; }
.qa-alert { flex: 0 0 auto; }

.qa-tabs {
  flex: 1;
  min-height: 0;
  overflow: hidden;

  :deep(.el-tabs__content) {
    height: calc(100% - 42px);
    overflow: auto;
  }
}

.qa-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-height: 280px;
}

.qa-kpis {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 10px;
}

.qa-subfilter {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.qa-filter-input {
  width: 220px;
}

.qa-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 12px;
  min-width: 0;

  &--2 {
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);

    @media (max-width: 1100px) {
      grid-template-columns: minmax(0, 1fr);
    }
  }
}

.qa-panel {
  min-width: 0;
  padding: 12px 14px 14px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 6px;
  background: #fff;
}

.qa-panel__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;

  h3 { margin: 0; font-size: 15px; color: #1f2d3d; }
  span { color: #909399; font-size: 12px; }
}

.qa-split {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 12px;

  h4 { margin: 0 0 6px; font-size: 13px; color: #606266; }

  @media (max-width: 900px) {
    grid-template-columns: minmax(0, 1fr);
  }
}

.qa-stat-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 10px;
}

.qa-stat {
  padding: 10px 12px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 4px;
  background: #fafcff;

  h4 { margin: 0 0 6px; font-size: 13px; color: #1f2d3d; }
  p { margin: 2px 0; color: #606266; font-size: 12px; }
  b { color: #1f2d3d; }
}

.qa-note {
  margin: 0;
  color: #909399;
  font-size: 12px;
  line-height: 1.6;
}

.qa-fail { color: #f56c6c; font-size: 12px; }
.qa-mini-select { width: 150px; }
</style>
