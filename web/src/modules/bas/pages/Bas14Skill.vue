<script setup lang="ts">
/**
 * BAS-14 员工技能矩阵。
 *
 * 派工 Agent 的打分公式里 `skill` 权重最高（0.35），所以这张表不是「档案装饰」，
 * 而是派工质量的直接输入 —— 技能填错，Agent 就会把急单排给不会做的人。
 *
 * 交互取舍：
 * - **左选人 + 右整表替换**：一个员工通常 3~6 条技能，一次全量提交比「逐行增删
 *   接口」简单且不会出现半保存状态；
 * - 等级 1~5 与熟练度系数分开：等级用于「能不能干」，系数用于「干得多快」
 *   （同一等级的老师傅和新手差异主要体现在系数上）。
 */
import { computed, onMounted, ref } from 'vue'

import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgIcon from '@/modules/cfg/components/CfgIcon.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'
import {
  fetchEmployeeSkills,
  fetchSkillEmployees,
  fetchSkillProcesses,
  saveEmployeeSkills,
  type EmployeeSkill,
  type SkillEmployee,
  type SkillInput,
  type SkillProcess,
} from '@/services/agentApi'

interface EditRow extends SkillInput {
  key: number
}

const loading = ref(true)
const error = ref('')
const saving = ref(false)
const notice = ref('')

const employees = ref<SkillEmployee[]>([])
const processes = ref<SkillProcess[]>([])
const keyword = ref('')
const activeId = ref<number | null>(null)
const rows = ref<EditRow[]>([])

let seed = 0

const activeEmployee = computed(
  () => employees.value.find((item) => item.id === activeId.value) ?? null,
)

const usedProcessIds = computed(() => new Set(rows.value.map((row) => row.processId)))

const availableProcesses = computed(() =>
  processes.value.filter((item) => !usedProcessIds.value.has(item.id)),
)

async function loadEmployees(): Promise<void> {
  employees.value = await fetchSkillEmployees(keyword.value)
  if (activeId.value === null && employees.value.length) {
    await selectEmployee(employees.value[0]?.id ?? null)
  }
}

async function load(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const [nextEmployees, nextProcesses] = await Promise.all([
      fetchSkillEmployees(''),
      fetchSkillProcesses(),
    ])
    employees.value = nextEmployees
    processes.value = nextProcesses
    if (employees.value.length) await selectEmployee(employees.value[0]?.id ?? null)
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    loading.value = false
  }
}

async function selectEmployee(employeeId: number | null): Promise<void> {
  if (!employeeId) return
  activeId.value = employeeId
  notice.value = ''
  try {
    const detail = await fetchEmployeeSkills(employeeId)
    rows.value = (detail.skills || []).map((skill: EmployeeSkill) => {
      seed += 1
      return {
        key: seed,
        processId: skill.processId,
        level: skill.level,
        efficiency: skill.efficiency,
        certNo: skill.certNo,
        certDate: skill.certDate,
        expireDate: skill.expireDate,
        remark: skill.remark,
      }
    })
  } catch (err) {
    error.value = errorMessage(err)
  }
}

function addRow(): void {
  const next = availableProcesses.value[0]
  if (!next) return
  seed += 1
  rows.value.push({
    key: seed,
    processId: next.id,
    level: 2,
    efficiency: 1,
    certNo: null,
    certDate: null,
    expireDate: null,
    remark: null,
  })
}

function removeRow(key: number): void {
  rows.value = rows.value.filter((row) => row.key !== key)
}

async function save(): Promise<void> {
  if (activeId.value === null) return
  saving.value = true
  notice.value = ''
  error.value = ''
  try {
    const payload: SkillInput[] = rows.value.map((row) => ({
      processId: row.processId,
      level: row.level,
      efficiency: row.efficiency,
      certNo: row.certNo || null,
      certDate: row.certDate || null,
      expireDate: row.expireDate || null,
      remark: row.remark || null,
    }))
    await saveEmployeeSkills(activeId.value, payload)
    notice.value = `已保存 ${payload.length} 条技能`
    await loadEmployees()
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    saving.value = false
  }
}

async function search(): Promise<void> {
  try {
    await loadEmployees()
  } catch (err) {
    error.value = errorMessage(err)
  }
}

onMounted(load)
</script>

<template>
  <CfgLayout page-id="BAS-14" :loading="loading" :error="error" @retry="load">
    <div class="ag-sections">
      <section class="ag-hero">
        <div>
          <div class="ag-hero__title">
            <CfgIcon name="star" :size="20" />
            员工技能矩阵
          </div>
          <p class="ag-hero__desc">
            派工 Agent 依赖这张表给「谁能干、干得多快」打分。等级 1~5 表示熟练度
            （1=见习，5=师带徒），效率系数用于调整标准工时（1.0 = 标准产能）。
          </p>
        </div>
        <div class="ag-hero__chips">
          <span class="ag-chip">{{ employees.length }} 名员工</span>
          <span class="ag-chip">{{ processes.length }} 道工序</span>
          <CfgButton size="sm" icon="refresh" @click="load">刷新</CfgButton>
        </div>
      </section>

      <div class="ag-work">
        <section class="ag-panel">
          <div class="ag-panel__head">
            {{ activeEmployee?.name || '选择员工' }}
            <span class="ag-chip">{{ rows.length }} 条技能</span>
          </div>
          <div class="ag-panel__body">
            <div v-if="notice" class="ag-warnbar" style="margin-bottom: 12px">
              {{ notice }}
            </div>

            <div class="ag-skill-row" style="font-size: 13px; color: var(--text-3)">
              <span>工序</span>
              <span>等级</span>
              <span>效率系数</span>
              <span>备注</span>
              <span />
            </div>
            <div v-if="!rows.length" class="ag-empty">
              还没有维护技能。点下面「添加工序」，否则派工时它会被当成「不会做」。
            </div>
            <div v-for="row in rows" :key="row.key" class="ag-skill-row" style="margin: 6px 0">
              <select v-model.number="row.processId" class="ag-select">
                <option v-for="item in processes" :key="item.id" :value="item.id">
                  {{ item.code }} {{ item.name }}
                </option>
              </select>
              <select v-model.number="row.level" class="ag-select">
                <option v-for="level in [1, 2, 3, 4, 5]" :key="level" :value="level">
                  L{{ level }}
                </option>
              </select>
              <input
                v-model.number="row.efficiency"
                class="ag-input"
                type="number"
                step="0.05"
                min="0.2"
                max="3"
              />
              <input v-model="row.remark" class="ag-input" placeholder="选填" />
              <CfgButton size="sm" icon="trash" @click="removeRow(row.key)">删</CfgButton>
            </div>

            <div class="ag-row" style="margin-top: 16px">
              <CfgButton
                size="sm"
                icon="plus"
                :disabled="!availableProcesses.length"
                @click="addRow"
              >
                添加工序
              </CfgButton>
              <CfgButton
                icon="save"
                :loading="saving"
                :disabled="activeId === null"
                @click="save"
              >
                保存
              </CfgButton>
              <span class="ag-chip">整表替换提交</span>
            </div>
          </div>
        </section>

        <section class="ag-panel">
          <div class="ag-panel__head">员工</div>
          <div class="ag-panel__body" style="border-bottom: 1px solid var(--line)">
            <div class="ag-row">
              <input
                v-model="keyword"
                class="ag-input"
                style="flex: 1"
                placeholder="工号 / 姓名"
                @keydown.enter="search"
              />
              <CfgButton size="sm" icon="filter" @click="search">查</CfgButton>
            </div>
          </div>
          <div class="ag-panel__body ag-panel__body--flush">
            <div class="ag-list">
              <div v-if="!employees.length" class="ag-empty">没有匹配的员工</div>
              <div
                v-for="item in employees"
                :key="item.id"
                class="ag-item ag-item--click"
                :style="item.id === activeId ? { background: 'var(--brand-50)' } : undefined"
                @click="selectEmployee(item.id)"
              >
                <div class="ag-item__head">
                  <span>{{ item.name }}</span>
                  <span class="ag-mono" style="color: var(--text-3)">{{ item.empNo }}</span>
                </div>
                <div class="ag-item__foot">
                  <span>{{ item.deptName || '未分部门' }}</span>
                  <span>{{ (item.skills || []).length }} 项技能</span>
                </div>
              </div>
            </div>
          </div>
        </section>
      </div>
    </div>
  </CfgLayout>
</template>
