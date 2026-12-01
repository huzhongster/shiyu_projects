<script setup lang="ts">
/**
 * MOB-01 工牌绑定。
 *
 * 工人换手机、换班次是常事，「这台手机是谁的」必须能自助说清楚：
 * 扫工牌码 → 绑定到当前账号；离职或换人时解绑。
 * 绑定后工人端才知道「我的任务」「我的工资」指的是谁。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { useAppStore } from '@/app/store'
import { employeeApi } from '@/services/masterDataApi'
import { mobileApi, type BindStatus } from '@/services/mobileApi'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'

const router = useRouter()
const store = useAppStore()

const loading = ref(false)
const busy = ref(false)
const status = ref<BindStatus | null>(null)
const error = ref('')
const code = ref('')
const options = ref<{ value: number; label: string }[]>([])
const picked = ref<number | null>(null)
const optionsLoading = ref(false)

const employee = computed(() => status.value?.employee ?? null)
const bound = computed(() => status.value?.bound === true)

async function load(): Promise<void> {
  loading.value = true
  try {
    status.value = await mobileApi.bindStatus()
    error.value = ''
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    loading.value = false
  }
}

async function loadOptions(): Promise<void> {
  if (options.value.length || optionsLoading.value) return
  optionsLoading.value = true
  try {
    const rows = await employeeApi.options('', 100)
    options.value = rows.map((row) => ({ value: row.id, label: `${row.label}${row.code ? ` (${row.code})` : ''}` }))
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    optionsLoading.value = false
  }
}

/** 工牌二维码常见形态：`EMP:F001:E001`；也允许直接打字工号。 */
function normalizeCode(raw: string): string {
  const text = raw.trim()
  if (!text) return ''
  const parts = text.split(':')
  return parts.length >= 3 ? (parts[2] ?? '') : text
}

async function bindByCode(): Promise<void> {
  const no = normalizeCode(code.value)
  if (!no) return
  busy.value = true
  error.value = ''
  try {
    status.value = await mobileApi.bind({ employeeNo: no })
    code.value = ''
    store.notify('工牌绑定成功', 'success')
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    busy.value = false
  }
}

async function bindById(): Promise<void> {
  if (!picked.value) return
  busy.value = true
  error.value = ''
  try {
    status.value = await mobileApi.bind({ employeeId: picked.value })
    picked.value = null
    store.notify('工牌绑定成功', 'success')
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    busy.value = false
  }
}

async function unbind(): Promise<void> {
  busy.value = true
  error.value = ''
  try {
    await mobileApi.unbind()
    await load()
    store.notify('已解绑，本机不再统计你的报工', 'success')
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    busy.value = false
  }
}

onMounted(() => {
  void load()
  void loadOptions()
})
</script>

<template>
  <div class="mob-bind" data-testid="mob-bind">
    <section v-if="bound && employee" class="mob-bind__card is-bound">
      <span class="mob-bind__label">当前工牌</span>
      <strong class="mob-bind__name">{{ employee.name }}</strong>
      <span class="mob-bind__no">{{ employee.employeeNo }}</span>
      <p class="mob-bind__tip">本机报工与工资都记在这张工牌上</p>
      <div class="mob-bind__actions">
        <button type="button" class="mob-btn mob-btn--ghost" :disabled="busy" @click="unbind">
          解绑更换
        </button>
        <button type="button" class="mob-btn mob-btn--primary" @click="router.push('/mobile/MOB-02')">
          回到首页
        </button>
      </div>
    </section>

    <template v-else>
      <p class="mob-bind__intro">
        {{ loading ? '正在读取绑定状态…' : '还没绑定工牌。扫一下工牌二维码，或直接填入工号。' }}
      </p>

      <form class="mob-bind__scan" @submit.prevent="bindByCode">
        <input
          v-model="code"
          type="text"
          autocomplete="off"
          placeholder="扫工牌码 / 输入工号（如 E001）"
          data-testid="mob-bind-input"
        />
        <button type="submit" :disabled="busy || !code.trim()">绑定</button>
      </form>

      <div class="mob-bind__or"><span>或者从名单里选</span></div>

      <label class="mob-bind__select">
        <select v-model.number="picked" data-testid="mob-bind-select">
          <option :value="null">{{ optionsLoading ? '加载中…' : '选择我的名字' }}</option>
          <option v-for="item in options" :key="item.value" :value="item.value">{{ item.label }}</option>
        </select>
        <button type="button" :disabled="busy || !picked" @click="bindById">确认</button>
      </label>
    </template>

    <p v-if="error" class="mob-alert" data-testid="mob-bind-error">{{ error }}</p>
  </div>
</template>

<style scoped>
.mob-bind {
  display: flex;
  flex-direction: column;
  gap: var(--mob-gap);
}

.mob-bind__card {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: var(--mob-pad);
  border: 1px solid var(--line);
  border-radius: 14px;
  background: var(--surface);
}

.mob-bind__card.is-bound {
  border-color: var(--brand-100);
  background: var(--brand-50);
}

.mob-bind__label {
  color: var(--text-3);
  font-size: var(--mob-t-xs);
}

.mob-bind__name {
  font-size: var(--mob-t-num);
  font-weight: 700;
  color: var(--brand-ink);
}

.mob-bind__no {
  color: var(--text-2);
  font-size: var(--mob-t-s);
  letter-spacing: 0.04em;
}

.mob-bind__tip {
  margin: 6px 0 0;
  color: var(--text-3);
  font-size: var(--mob-t-xs);
}

.mob-bind__actions {
  display: flex;
  gap: 10px;
  margin-top: 14px;
}

.mob-bind__actions .mob-btn {
  flex: 1;
}

.mob-bind__intro {
  margin: 0;
  color: var(--text-2);
  font-size: var(--mob-t-s);
  line-height: 1.6;
}

.mob-bind__scan {
  display: flex;
  gap: 8px;
}

.mob-bind__scan input {
  flex: 1;
  min-height: var(--mob-input-h);
  padding: 0 12px;
  border: 1px solid var(--line-strong);
  border-radius: 10px;
  background: var(--surface);
  color: var(--text-1);
  font-size: var(--mob-t);
}

.mob-bind__scan button,
.mob-bind__select button {
  min-width: 76px;
  min-height: var(--mob-input-h);
  border: 0;
  border-radius: 10px;
  background: var(--brand-500);
  color: #fff;
  font-size: var(--mob-t);
}

.mob-bind__scan button:disabled,
.mob-bind__select button:disabled {
  opacity: 0.45;
}

.mob-bind__or {
  display: flex;
  align-items: center;
  gap: 10px;
  color: var(--text-3);
  font-size: var(--mob-t-xs);
}

.mob-bind__or::before,
.mob-bind__or::after {
  content: '';
  flex: 1;
  height: 1px;
  background: var(--line);
}

.mob-bind__select {
  display: flex;
  gap: 8px;
}

.mob-bind__select select {
  flex: 1;
  min-height: var(--mob-input-h);
  padding: 0 10px;
  border: 1px solid var(--line-strong);
  border-radius: 10px;
  background: var(--surface);
  color: var(--text-1);
  font-size: var(--mob-t);
}

.mob-btn {
  min-height: var(--mob-btn-h);
  padding: 0 16px;
  border-radius: 10px;
  font-size: var(--mob-t-l);
  font-weight: 600;
}

.mob-btn--primary {
  border: 0;
  background: var(--brand-500);
  color: #fff;
}

.mob-btn--ghost {
  border: 1px solid var(--line-strong);
  background: var(--surface);
  color: var(--text-1);
}

.mob-alert {
  margin: 0;
  padding: 10px 12px;
  border-radius: 10px;
  background: var(--danger-soft);
  color: var(--danger);
  font-size: var(--mob-t-xs);
}
</style>
