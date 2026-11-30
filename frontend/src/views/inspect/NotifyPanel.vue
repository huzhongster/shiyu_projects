<script setup lang="ts">
/**
 * 通知通道自检。
 *
 * ## 这个弹窗要回答的唯一问题
 *
 * 「告警出来了，邮件发出去了吗？」——`ready=false` 时**必须给出下一步动作**，
 * 而不是只说「未配置」。后端 `describe_channels()` 会把原因写成人话（例如
 * 「未配置 SMTP 主机（NOTIFY_SMTP_HOST 或 config/notify_config.json）」），
 * 这里原样展示。
 *
 * ## `sent=false` 不是异常
 *
 * 自检接口即使发不出去也返回 200，用 `sent` + `reason` 表达结果。因为「配置
 * 不完整」是最常见的正常状态（本地开发必然没有 SMTP），当成错误会让人以为
 * 接口坏了。
 *
 * ## 自检绕过启用开关
 *
 * 可以「先配好、先验证，再打开通道」。所以 `enabled=false` 的通道也能测。
 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { getChannels, testNotify, type ChannelReport, type NotifyTestResult } from '@/api/inspect'
import { useRequestGuard } from '@/views/production/useRequestGuard.js'

const props = defineProps<{ modelValue: boolean }>()

const emit = defineEmits<{ (event: 'update:modelValue', value: boolean): void }>()
// 弹窗关掉时 `getChannels` 可能还在路上，回来不许写状态
const guard = useRequestGuard()

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value),
})

const report = ref<ChannelReport | null>(null)
const loading = ref(false)
const failed = ref('')

const channel = ref('email')
const to = ref('')
const note = ref('')
const sending = ref(false)
const result = ref<NotifyTestResult | null>(null)

const load = async () => {
  const token = guard.begin()
  loading.value = true
  failed.value = ''
  try {
    const { data } = await getChannels()
    if (!guard.isCurrent(token)) return
    report.value = data || null
  } catch (error: any) {
    if (!guard.isCurrent(token)) return
    report.value = null
    failed.value = error?.msg || '接口不可用'
  } finally {
    if (guard.isCurrent(token)) loading.value = false
  }
}

onBeforeUnmount(() => guard.invalidate())

watch(
  () => props.modelValue,
  (open) => {
    if (!open) return
    result.value = null
    load()
  },
)

const sendTest = async () => {
  sending.value = true
  result.value = null
  try {
    result.value = await testNotify({ channel: channel.value as any, to: to.value.trim(), note: note.value.trim() })
    if (result.value.sent) ElMessage.success(`测试通知已发出（${result.value.channel}）`)
    else ElMessage.warning('没有发出：见下方原因')
  } catch (error: any) {
    ElMessage.error(error?.msg || '自检失败')
  } finally {
    sending.value = false
  }
}

/** 通道 → 中文名。 */
const CHANNEL_LABEL: Record<string, string> = { email: '邮件', sms: '短信', webhook: 'Webhook' }
const channelLabel = (value: string) => CHANNEL_LABEL[value] || value

/** 通道排序：先启用的，再按名字。前端只排序，不改写后端状态。 */
const channels = computed(() => {
  const list = [...(report.value?.channels || [])]
  return list.sort((a, b) => Number(b.enabled) - Number(a.enabled) || a.channel.localeCompare(b.channel))
})

const summary = computed(() => {
  const list = report.value?.channels || []
  return {
    ready: list.filter((item) => item.ready).length,
    enabled: list.filter((item) => item.enabled).length,
    total: list.length,
  }
})
</script>

<template>
  <el-dialog v-model="visible" title="通知通道自检" width="720px" top="8vh" append-to-body>
    <el-alert
      v-if="failed"
      type="error"
      :closable="false"
      show-icon
      :title="`通道配置不可用：${failed}`"
    />

    <div v-else v-loading="loading" class="ins-notify">
      <template v-if="report">
        <div class="ins-notify-bar">
          <el-tag :type="report.ready ? 'success' : 'warning'" effect="plain" size="small">
            {{ report.ready ? '至少一个通道可用' : '没有可用的通道' }}
          </el-tag>
          <el-tag :type="report.enabled ? 'info' : 'info'" effect="plain" size="small">
            总开关{{ report.enabled ? '已开' : '已关' }}
          </el-tag>
          <span class="muted">
            可用 {{ summary.ready }}/{{ summary.total }} · 启用 {{ summary.enabled }} 个 · 去重 {{ report.dedupeMinutes }} 分钟 · 单轮最多 {{ report.maxPerRun }} 条
          </span>
        </div>

        <ul class="ins-channels">
          <li v-for="item in channels" :key="item.channel" :class="{ 'is-off': !item.enabled }">
            <div class="ins-channel-head">
              <strong>{{ item.name || channelLabel(item.channel) }}</strong>
              <el-tag v-if="item.enabled" size="small" type="info" effect="plain">已启用</el-tag>
              <el-tag v-else size="small" type="info" effect="plain">已停用</el-tag>
              <el-tag :type="item.ready ? 'success' : 'danger'" size="small" effect="plain">
                {{ item.ready ? '配置就绪' : '配置缺失' }}
              </el-tag>
              <span class="muted">最低等级 {{ item.minLevel }}</span>
            </div>
            <p v-if="!item.ready" class="ins-channel-reason">{{ item.reason }}</p>
            <p v-else class="ins-channel-reason is-ok">
              {{ item.recipients?.length ? `收件人：${item.recipients.join('、')}` : '未限制收件人（用配置里的默认值）' }}
            </p>
            <div class="ins-channel-meta">
              <span v-if="item.kinds?.length">适用种类：{{ item.kinds.join('、') }}</span>
              <span v-else>适用种类：不限</span>
              <span v-if="item.cc?.length">抄送：{{ item.cc.join('、') }}</span>
            </div>
          </li>
        </ul>

        <section v-if="report.routes?.length" class="ins-routes">
          <h4>按种类的路由</h4>
          <ul>
            <li v-for="(route, index) in report.routes" :key="index">
              <span class="mono">{{ route.kind }}</span>
              <span>→ {{ (route.channels || []).join('、') }}</span>
              <span class="muted">最低等级 {{ route.min_level }}</span>
            </li>
          </ul>
        </section>
      </template>

      <section class="ins-test">
        <h4>发一条测试通知</h4>
        <p class="muted ins-test-hint">
          自检绕过通道启用开关（可以先配好再打开），但不会写告警台账。
        </p>
        <div class="ins-test-form">
          <el-select v-model="channel" size="small" style="width: 120px">
            <el-option label="邮件" value="email" />
            <el-option label="短信" value="sms" />
            <el-option label="Webhook" value="webhook" />
          </el-select>
          <el-input v-model="to" size="small" placeholder="收件人（留空用配置里的默认收件人）" style="width: 260px" />
          <el-button type="primary" size="small" :loading="sending" @click="sendTest">发送测试</el-button>
        </div>

        <div v-if="result" class="ins-test-result" :class="{ 'is-ok': result.sent }">
          <div class="ins-test-result-head">
            <el-tag :type="result.sent ? 'success' : 'warning'" size="small" effect="plain">
              {{ result.sent ? '已发出' : '未发出' }}
            </el-tag>
            <span class="mono">{{ result.channel }}</span>
            <span v-if="result.to?.length" class="muted">{{ result.to.join('、') }}</span>
            <span v-if="result.elapsedMs != null" class="mono muted">{{ result.elapsedMs }} ms</span>
          </div>
          <p v-if="!result.sent" class="ins-test-reason">{{ result.reason }}</p>
          <p v-else class="muted ins-test-reason">请到收件箱确认是否收到「巡检中心测试通知」。</p>
        </div>
      </section>

      <p class="ins-foot">
        凭据不写在代码里：环境变量 <code>NOTIFY_SMTP_*</code> / <code>NOTIFY_SMS_*</code> /
        <code>NOTIFY_WEBHOOK_*</code>，或 <code>config/notify_config.json</code>（不进版本库）。
        通道开关与等级门槛在 <code>conf/notify_channels.json</code>。
      </p>
    </div>

    <template #footer>
      <el-button size="small" :loading="loading" @click="load">重新读取</el-button>
      <el-button size="small" type="primary" @click="visible = false">关闭</el-button>
    </template>
  </el-dialog>
</template>

<style scoped lang="scss">
.ins-notify {
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-height: 68vh;
  overflow-y: auto;
}

.ins-notify-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 10px;
  font-size: 12px;
}

.ins-channels {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;

  li {
    padding: 8px 10px;
    background: #fafcff;
    border: 1px solid var(--el-border-color-lighter);
    border-radius: 4px;
  }

  li.is-off {
    background: #f7f8fa;
  }
}

.ins-channel-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 8px;
  font-size: 13px;
  color: #1f2d3d;
}

.ins-channel-reason {
  margin: 4px 0 0;
  font-size: 12px;
  line-height: 1.6;
  color: #c45656;

  &.is-ok {
    color: #4a5b6d;
  }
}

.ins-channel-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
  margin-top: 2px;
  font-size: 11px;
  color: #9aa4ad;
}

.ins-routes {
  h4 {
    margin: 0 0 4px;
    font-size: 12px;
    font-weight: 600;
    color: #1f2d3d;
  }

  ul {
    display: flex;
    flex-direction: column;
    gap: 2px;
    margin: 0;
    padding: 0;
    list-style: none;
    font-size: 12px;
  }

  li {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }
}

.ins-test {
  padding-top: 8px;
  border-top: 1px solid var(--el-border-color-lighter);

  h4 {
    margin: 0;
    font-size: 13px;
    font-weight: 600;
    color: #1f2d3d;
  }
}

.ins-test-hint {
  margin: 2px 0 6px;
  font-size: 11px;
}

.ins-test-form {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.ins-test-result {
  margin-top: 8px;
  padding: 6px 8px;
  background: #fffaf1;
  border: 1px solid #f0d6a7;
  border-radius: 4px;

  &.is-ok {
    background: #f2faf5;
    border-color: #bfe3cd;
  }
}

.ins-test-result-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 10px;
  font-size: 12px;
}

.ins-test-reason {
  margin: 4px 0 0;
  font-size: 12px;
  line-height: 1.6;
  color: #8b2020;
}

.ins-foot {
  margin: 0;
  font-size: 11px;
  line-height: 1.7;
  color: #9aa4ad;

  code {
    padding: 0 3px;
    font-size: 11px;
    background: #eef2f7;
    border-radius: 2px;
  }
}
</style>
