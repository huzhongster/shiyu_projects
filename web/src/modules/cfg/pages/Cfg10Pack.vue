<script setup lang="ts">
/**
 * CFG-10 配置包（F-PLT-006 + F-PLT-007）
 *
 * 三件事：
 * 1. **定制健康度**：`/health` 实时算分（字段/规则/模板/事件/看板/计价/DDL/术语），
 *    超过 {{ 60 }} 分禁止导出配置包（BR-PLT-071）；
 * 2. **导出**：把当前租户配置打包成版本，写入 `pack` / `pack_version`；
 * 3. **安装**：预检对比 packDefault / tenantOverride / 冲突，再按
 *    `SKIP_EXISTING`（保留租户修改）或 `OVERWRITE`（覆盖）落库。
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'

import { useAppStore } from '@/app/store'
import AppTag from '@/components/ui/AppTag.vue'
import { healthApi, packsApi } from '@/services/packApi'
import type {
  HealthResult,
  PackDetail,
  PackInstalled,
  PackJob,
  PackOverride,
  PackPreflight,
  PackRow,
} from '@/services/packApi'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgIcon from '@/modules/cfg/components/CfgIcon.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import '@/modules/cfg/cfg.css'

const store = useAppStore()

const packs = useAsyncData(() => packsApi.list(), { list: [] as PackRow[], total: 0 })
const health = useAsyncData(
  () => healthApi.compute(),
  {
    score: 0,
    tier: '',
    tierLabel: '',
    breakdown: [],
    exportable: true,
    exportLimit: 60,
    suggestions: [],
  } as HealthResult,
)
const jobs = useAsyncData(() => packsApi.jobs(20), { list: [] as PackJob[], total: 0 })
const installed = useAsyncData(() => packsApi.installed(), { list: [] as PackInstalled[], total: 0 })
const overrides = useAsyncData(() => packsApi.overrides(), { list: [] as PackOverride[], total: 0 })

const selectedId = ref<number | null>(null)
const detail = ref<PackDetail | null>(null)
const detailLoading = ref(false)

const activeTab = ref<'export' | 'install' | 'overrides'>('export')
const exporting = ref(false)
const installing = ref(false)
const preflighting = ref(false)
const preflight = ref<PackPreflight | null>(null)
const preflightError = ref('')

const exportForm = reactive({ code: '', name: '', version: '1.0.0', industryCode: '', remark: '' })
const installForm = reactive({ version: '', mode: 'SKIP_EXISTING', keepExisting: true })

const loading = computed(
  () => packs.loading.value || health.loading.value || jobs.loading.value || installed.loading.value,
)
const errorText = computed(
  () => packs.error.value || health.error.value || jobs.error.value || installed.error.value,
)

const score = computed(() => Number(health.data.value.score ?? 0))
const exportLimit = computed(() => Number(health.data.value.exportLimit ?? 60))
const overLimit = computed(() => score.value > exportLimit.value)
const scorePercent = computed(() => Math.min(100, Math.round((score.value / exportLimit.value) * 100)))

const versions = computed(() => detail.value?.versions ?? [])
const selectedPack = computed(() => packs.data.value.list.find((row) => row.id === selectedId.value) ?? null)

/** 已安装的包 -> 字典，用于列表展示安装状态。 */
const installedMap = computed(() => {
  const map = new Map<number, PackInstalled>()
  for (const row of installed.data.value.list) map.set(row.packId, row)
  return map
})

async function selectPack(row: PackRow): Promise<void> {
  selectedId.value = row.id
  detail.value = null
  preflight.value = null
  preflightError.value = ''
  detailLoading.value = true
  try {
    const data = await packsApi.detail(row.id)
    detail.value = data
    installForm.version = data.latestVersion ?? data.versions[0]?.version ?? ''
    exportForm.code = exportForm.code || data.code
    exportForm.name = exportForm.name || data.name
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    detailLoading.value = false
  }
}

watch(selectedId, () => {
  preflight.value = null
  preflightError.value = ''
})

/* ------------------------------------------------------------------ 导出 */
async function runExport(): Promise<void> {
  if (!exportForm.code.trim() || !exportForm.name.trim()) {
    store.notify('请填写配置包编码与名称', 'error')
    return
  }
  if (overLimit.value) {
    store.notify(`定制健康分 ${score.value} 超过 ${exportLimit.value}，无法导出配置包`, 'error')
    return
  }
  exporting.value = true
  try {
    const result = await packsApi.exportPack({
      code: exportForm.code.trim(),
      name: exportForm.name.trim(),
      version: exportForm.version.trim() || '1.0.0',
      industryCode: exportForm.industryCode.trim() || null,
      remark: exportForm.remark.trim() || null,
    })
    store.notify(`配置包已导出（${result.version}，健康分 ${result.healthScore}）`, 'success')
    await Promise.all([packs.reload(), health.reload()])
    if (result.packId) await selectPackById(Number(result.packId))
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    exporting.value = false
  }
}

async function selectPackById(id: number): Promise<void> {
  const row = packs.data.value.list.find((item) => item.id === id)
  if (row) {
    await selectPack(row)
    return
  }
  selectedId.value = id
  try {
    detail.value = await packsApi.detail(id)
    installForm.version = detail.value.latestVersion ?? detail.value.versions[0]?.version ?? ''
  } catch {
    /* 忽略：列表刷新后重试 */
  }
}

/* ------------------------------------------------------------ 预检/安装 */
async function runPreflight(): Promise<void> {
  if (!selectedId.value) {
    preflightError.value = '请先在左侧选择配置包'
    return
  }
  preflighting.value = true
  preflightError.value = ''
  try {
    preflight.value = await packsApi.preflight({
      packId: selectedId.value,
      version: installForm.version || undefined,
    })
  } catch (err) {
    preflight.value = null
    preflightError.value = errorMessage(err)
  } finally {
    preflighting.value = false
  }
}

async function runInstall(): Promise<void> {
  if (!selectedId.value) {
    store.notify('请先在左侧选择配置包', 'error')
    return
  }
  installing.value = true
  try {
    const result = await packsApi.install(selectedId.value, {
      version: installForm.version || undefined,
      mode: installForm.mode,
      keepExisting: installForm.keepExisting,
    })
    store.notify(`安装完成：${String((result as { jobNo?: string }).jobNo ?? '已提交')}`, 'success')
    await Promise.all([jobs.reload(), installed.reload(), overrides.reload(), health.reload()])
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    installing.value = false
  }
}

async function reloadAll(): Promise<void> {
  await Promise.all([
    packs.reload(),
    health.reload(),
    jobs.reload(),
    installed.reload(),
    overrides.reload(),
  ])
}

function toneOf(action: string): 'done' | 'warning' | 'delay' | 'neutral' {
  if (action === 'CREATE') return 'done'
  if (action === 'CONFLICT') return 'delay'
  if (action === 'UPDATE') return 'warning'
  return 'neutral'
}

onMounted(() => {
  void reloadAll()
  void health.reload()
})
</script>

<template>
  <CfgLayout page-id="CFG-10" :loading="loading" :error="errorText" @retry="reloadAll">
    <template #head>
      <span class="cfg-muted">
        配置包 = 当前租户的标准配置快照；定制分超过 {{ exportLimit }} 分说明偏离产品标准，需先瘦身再导出。
      </span>
    </template>
    <template #head-actions>
      <CfgButton variant="soft" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="check" :loading="health.loading.value" @click="health.reload()">
        重新算分
      </CfgButton>
    </template>

    <template #left>
      <div class="cfg-stack">
        <div class="cfg-panel">
          <div class="cfg-panel__head">
            健康度
            <AppTag :tone="overLimit ? 'delay' : 'done'" size="sm">
              {{ health.data.value.tierLabel || health.data.value.tier }}
            </AppTag>
          </div>
          <div class="cfg-panel__body">
            <div class="cfg-stat">
              <span class="cfg-stat__head">
                <span class="cfg-stat__icon"><CfgIcon name="sliders" :size="15" /></span>
                <span class="cfg-stat__label">定制分 / 导出上限</span>
              </span>
              <span class="cfg-stat__value">
                <span :class="overLimit ? 'cfg-danger cfg-strong' : 'cfg-strong'">{{ score }}</span>
                <span class="cfg-muted"> / {{ exportLimit }}</span>
              </span>
            </div>
            <div class="cfg-meter">
              <div class="cfg-meter__bar" :style="{ width: `${scorePercent}%`, background: overLimit ? 'var(--danger, #d9534f)' : undefined }"></div>
            </div>
            <div class="cfg-stack" style="margin-top: var(--sp-3)">
              <div v-for="item in health.data.value.breakdown" :key="item.key" class="cfg-kv">
                <span class="cfg-kv__label">{{ item.label }}</span>
                <span class="cfg-kv__value cfg-mono">{{ item.count }} × {{ item.weight }} = {{ item.score }}</span>
              </div>
            </div>
            <div v-if="health.data.value.suggestions.length" class="cfg-alert">
              <span class="cfg-alert__icon">!</span>
              <span class="cfg-alert__text">{{ health.data.value.suggestions.join('；') }}</span>
            </div>
          </div>
        </div>

        <div class="cfg-panel">
          <div class="cfg-panel__head">
            配置包<span class="cfg-muted">{{ packs.data.value.total }} 个</span>
          </div>
          <div class="cfg-panel__body cfg-panel__body--tight">
            <div class="cfg-list">
              <button
                v-for="row in packs.data.value.list"
                :key="row.id"
                type="button"
                class="cfg-list__item"
                :class="{ 'is-active': row.id === selectedId }"
                @click="selectPack(row)"
              >
                <span class="cfg-list__icon"><CfgIcon name="box" :size="15" /></span>
                <span class="cfg-list__item-main">
                  {{ row.name }}
                  <span class="cfg-list__item-sub cfg-mono">{{ row.code }} · v{{ row.latestVersion }}</span>
                </span>
                <AppTag v-if="installedMap.get(row.id)" tone="done" size="sm">已安装</AppTag>
                <span v-else class="cfg-muted">未安装</span>
              </button>
              <div v-if="!packs.data.value.list.length" class="cfg-empty">还没有配置包，可先导出当前配置</div>
            </div>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        <div class="cfg-inline">
          <CfgButton
            :variant="activeTab === 'export' ? 'soft' : 'ghost'"
            size="sm"
            icon="save"
            @click="activeTab = 'export'"
          >
            导出
          </CfgButton>
          <CfgButton
            :variant="activeTab === 'install' ? 'soft' : 'ghost'"
            size="sm"
            icon="layers"
            @click="activeTab = 'install'"
          >
            安装
          </CfgButton>
          <CfgButton
            :variant="activeTab === 'overrides' ? 'soft' : 'ghost'"
            size="sm"
            icon="sliders"
            @click="activeTab = 'overrides'"
          >
            三方值
          </CfgButton>
        </div>
        <span v-if="selectedPack" class="cfg-muted">
          {{ selectedPack.name }} · {{ selectedPack.code }}
        </span>
      </div>
      <div class="cfg-panel__body">
        <!-- 导出 -->
        <template v-if="activeTab === 'export'">
          <div v-if="overLimit" class="cfg-alert">
            <span class="cfg-alert__icon">!</span>
            <span class="cfg-alert__text">
              当前定制分 {{ score }} 超过上限 {{ exportLimit }}，导出会被拒绝。请先按左侧建议瘦身配置。
            </span>
          </div>
          <div class="cfg-inline" style="gap: var(--sp-4)">
            <CfgField label="包编码" required>
              <input v-model="exportForm.code" class="cfg-input cfg-mono" placeholder="PKG-METAL" style="width: 180px" />
            </CfgField>
            <CfgField label="包名称" required>
              <input v-model="exportForm.name" class="cfg-input" placeholder="金属加工标准配置" style="width: 220px" />
            </CfgField>
            <CfgField label="版本" hint="语义化版本">
              <input v-model="exportForm.version" class="cfg-input cfg-mono" placeholder="1.0.0" style="width: 130px" />
            </CfgField>
            <CfgField label="行业编码" hint="如 METAL / PLASTIC">
              <input v-model="exportForm.industryCode" class="cfg-input cfg-mono" style="width: 140px" />
            </CfgField>
          </div>
          <CfgField label="备注">
            <input v-model="exportForm.remark" class="cfg-input" placeholder="选填" />
          </CfgField>
          <div class="cfg-inline">
            <CfgButton
              variant="primary"
              icon="save"
              :loading="exporting"
              :disabled="overLimit"
              @click="runExport"
            >
              导出配置包
            </CfgButton>
            <span class="cfg-field__hint">
              导出会把字段/规则/模板/事件/看板/编号规则/术语别名打包为版本快照。
            </span>
          </div>
        </template>

        <!-- 安装 -->
        <template v-else-if="activeTab === 'install'">
          <div v-if="!selectedId" class="cfg-empty">请先在左侧选择要安装的配置包</div>
          <template v-else>
            <div class="cfg-inline" style="gap: var(--sp-4)">
              <CfgField label="版本">
                <select v-model="installForm.version" class="cfg-select" style="width: 160px">
                  <option v-for="row in versions" :key="row.version" :value="row.version">
                    v{{ row.version }}{{ row.healthScore !== null && row.healthScore !== undefined ? `（分 ${row.healthScore}）` : '' }}
                  </option>
                </select>
              </CfgField>
              <CfgField label="冲突处理" hint="已存在的同键配置如何取舍">
                <select v-model="installForm.mode" class="cfg-select" style="width: 200px">
                  <option value="SKIP_EXISTING">保留租户配置（跳过）</option>
                  <option value="OVERWRITE">覆盖为包内容</option>
                </select>
              </CfgField>
              <CfgField label="保留租户修改">
                <label class="cfg-check">
                  <input v-model="installForm.keepExisting" type="checkbox" />
                  冲突项不覆盖
                </label>
              </CfgField>
              <CfgButton variant="soft" icon="filter" :loading="preflighting" @click="runPreflight">
                预检
              </CfgButton>
              <CfgButton variant="primary" icon="layers" :loading="installing" @click="runInstall">
                安装
              </CfgButton>
            </div>

            <div v-if="detailLoading" class="cfg-muted">加载包详情…</div>
            <div v-if="preflightError" class="cfg-alert">
              <span class="cfg-alert__icon">!</span>
              <span class="cfg-alert__text">{{ preflightError }}</span>
            </div>
            <template v-if="preflight">
              <div class="cfg-inline" style="gap: var(--sp-4)">
                <AppTag tone="neutral" size="sm">新增 {{ preflight.summary.create }}</AppTag>
                <AppTag tone="warning" size="sm">更新 {{ preflight.summary.update }}</AppTag>
                <AppTag tone="neutral" size="sm">一致 {{ preflight.summary.same }}</AppTag>
                <AppTag tone="delay" size="sm">冲突 {{ preflight.summary.conflict }}</AppTag>
                <AppTag :tone="preflight.platformCompatible ? 'done' : 'delay'" size="sm">
                  平台版本 {{ preflight.platformCompatible ? '兼容' : '不兼容' }}
                </AppTag>
              </div>
              <div style="max-height: 320px; overflow: auto">
                <table class="cfg-table">
                  <thead>
                    <tr>
                      <th>资源</th>
                      <th>业务键</th>
                      <th style="width: 90px">动作</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="(item, index) in preflight.list" :key="index">
                      <td class="cfg-mono">{{ item.assetType }}</td>
                      <td>{{ item.key }}</td>
                      <td>
                        <AppTag :tone="toneOf(item.action)" size="sm">{{ item.action }}</AppTag>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </template>
          </template>
        </template>

        <!-- 三方值 -->
        <template v-else>
          <div style="max-height: 380px; overflow: auto">
            <table class="cfg-table">
              <thead>
                <tr>
                  <th>模块</th>
                  <th>对象</th>
                  <th>字段</th>
                  <th>包默认值</th>
                  <th>租户覆盖值</th>
                  <th>生效值</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in overrides.data.value.list" :key="row.id">
                  <td class="cfg-mono">{{ row.module }}</td>
                  <td class="cfg-mono">{{ row.bizKey }}</td>
                  <td class="cfg-mono">{{ row.fieldKey }}</td>
                  <td>{{ row.packDefault ?? '—' }}</td>
                  <td :class="row.tenantOverride ? 'cfg-strong' : 'cfg-muted'">{{ row.tenantOverride ?? '—' }}</td>
                  <td class="cfg-mono">{{ row.effective ?? '—' }}</td>
                </tr>
              </tbody>
            </table>
            <div v-if="!overrides.data.value.list.length" class="cfg-empty">
              安装配置包后，此处会列出包默认值 / 租户覆盖值 / 生效值三方对比。
            </div>
          </div>
        </template>
      </div>
    </div>

    <template #right>
      <div class="cfg-stack">
        <div class="cfg-panel">
          <div class="cfg-panel__head">
            安装任务<span class="cfg-muted">{{ jobs.data.value.total }} 条</span>
          </div>
          <div class="cfg-panel__body cfg-panel__body--tight">
            <div class="cfg-list">
              <div v-for="job in jobs.data.value.list" :key="job.id" class="cfg-list__item">
                <span class="cfg-list__icon"><CfgIcon name="layers" :size="14" /></span>
                <span class="cfg-list__item-main">
                  {{ job.jobNo }}
                  <span class="cfg-list__item-sub">
                    v{{ job.version }} · {{ job.mode }}
                  </span>
                </span>
                <AppTag :tone="job.status === 'DONE' ? 'done' : job.status === 'FAILED' ? 'delay' : 'warning'" size="sm">
                  {{ job.status }}
                </AppTag>
              </div>
              <div v-if="!jobs.data.value.list.length" class="cfg-empty">暂无安装任务</div>
            </div>
          </div>
        </div>

        <div class="cfg-panel">
          <div class="cfg-panel__head">已安装</div>
          <div class="cfg-panel__body cfg-panel__body--tight">
            <div class="cfg-list">
              <div v-for="row in installed.data.value.list" :key="row.packId" class="cfg-list__item">
                <span class="cfg-list__item-main">
                  包 #{{ row.packId }}
                  <span class="cfg-list__item-sub">v{{ row.version }} · {{ row.mode }}</span>
                </span>
                <span class="cfg-muted">{{ row.installedAt ?? '-' }}</span>
              </div>
              <div v-if="!installed.data.value.list.length" class="cfg-empty">尚未安装任何配置包</div>
            </div>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>
</template>
