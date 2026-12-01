<template>
  <div class="modal-mask" @click.self="$emit('close')">
    <div class="modal" role="dialog" aria-modal="true">
      <div class="modal-head">
        <span class="tag" :class="lvlTag(alarm.level)">{{ tEnum('level', alarm.level) }}</span>
        <h3>{{ alarm.title }}</h3>
        <button class="modal-close" @click="$emit('close')" :aria-label="t('common.close')">✕</button>
      </div>
      <div class="modal-body">
        <div class="detail-section">
          <h4><span class="sec-icon">◈</span>{{ t('事件信息') }}</h4>
          <div class="kv-grid">
            <div><span class="k">{{ t('告警编号：') }}</span><span class="v">{{ alarm.id }}</span></div>
            <div><span class="k">{{ t('触发时间：') }}</span><span class="v">{{ alarm.time }}</span></div>
            <div><span class="k">{{ t('监控点位：') }}</span><span class="v">{{ alarm.point }}</span></div>
            <div><span class="k">{{ t('来源：') }}</span><span class="v">{{ tEnum('source', alarm.source, alarm.source) }}</span></div>
            <div><span class="k">{{ t('当前状态：') }}</span><span class="v">{{ tEnum('status', alarm.status) }}</span></div>
          </div>
        </div>

        <template v-if="alarm.rootCause">
          <div class="detail-section">
            <h4><span class="sec-icon">◎</span>{{ t('根因描述（四维根因分析）') }}</h4>
            <div class="desc-box">
              <p style="margin-bottom:12px">
                <span class="tag" :class="dimTag(alarm.rootCause.dim)">{{ tEnum('dim', alarm.rootCause.dim) }}</span>
                <span class="tag tag-gray" style="margin-left:8px">{{ t('置信度 {v}', { v: alarm.rootCause.certainty }) }}</span>
                <span class="tag tag-gray" style="margin-left:8px">{{ t('责任方 {v}', { v: alarm.rootCause.supplier }) }}</span>
              </p>
              <p><b>{{ t('根因：') }}</b>{{ alarm.rootCause.cause }}</p>
              <p style="margin-top:8px"><b>{{ t('标注依据：') }}</b>{{ alarm.rootCause.evidence }}</p>
            </div>
          </div>

          <div class="detail-section" v-if="alarm.trace">
            <h4><span class="sec-icon">⇄</span>{{ t('追溯分析') }}</h4>
            <div class="chain">
              <div class="chain-step" v-if="alarm.trace.batch">
                <div class="chain-node-icon danger">{{ t('批') }}</div>
                <div class="chain-body"><span class="t">{{ t('物料批次：{v}', { v: alarm.trace.batch }) }}</span></div>
              </div>
              <div class="chain-step" v-for="(c, i) in alarm.trace.chain" :key="i">
                <div class="chain-node-icon" :class="{ danger: c.indexOf('超标') >= 0 || c.indexOf('问题') >= 0 }">{{ i + 1 }}</div>
                <div class="chain-body"><span class="t">{{ c }}</span></div>
              </div>
              <div class="chain-step">
                <div class="chain-node-icon">{{ t('备') }}</div>
                <div class="chain-body"><span class="t">{{ t('关联设备：{v}', { v: alarm.trace.equipment || '—' }) }}</span>
                  <span style="color:var(--text-dim)">　{{ t('受影响车辆：{v}', { v: alarm.trace.affected != null ? t('{n} 台', { n: alarm.trace.affected }) : '—' }) }}</span></div>
              </div>
              <div class="chain-step">
                <div class="chain-node-icon">{{ t('结') }}</div>
                <div class="chain-body"><span class="t">{{ t('追溯结论：') }}</span>
                  <span v-if="alarm.trace.conclusionRedacted" style="color:var(--text-dim)">
                    {{ t('需管理员权限（X-Role: admin）') }}{{ alarm.trace.linkId ? ' · ' + t('链路 {id}', { id: alarm.trace.linkId }) : '' }}</span>
                  <span v-else>{{ alarm.trace.conclusion || '—' }}</span></div>
              </div>
            </div>
          </div>

          <div class="detail-section" v-if="alarm.action">
            <h4><span class="sec-icon">✎</span>{{ t('整改联动') }}</h4>
            <div class="desc-box">
              <p><b>{{ t('关联工单：') }}</b>{{ alarm.action.rw }}　<b>{{ t('责任部门：') }}</b>{{ alarm.action.dept }}</p>
              <p style="margin-top:8px"><b>{{ t('整改措施：') }}</b>{{ alarm.action.measure }}</p>
              <p style="margin-top:8px"><b>{{ t('验证结果：') }}</b>{{ alarm.action.result || '—' }}
                <span class="tag" :class="alarm.action.closed ? 'tag-green' : 'tag-yellow'" style="margin-left:8px">
                  {{ alarm.action.closed ? t('已闭环') : t('进行中') }}</span></p>
            </div>
          </div>
        </template>
        <div class="detail-section" v-else>
          <div class="desc-box" style="color:var(--text-dim)">
            {{ t('该告警为常规过程波动告警，已按三级告警策略推送值班工程师持续关注；未触发根因分析流程。') }}
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { lvlTag, dimTag } from '@/utils/format';
import { useLocale } from '@/i18n';
import { tEnum } from '@/i18n/enums';

const { t } = useLocale();

defineProps({ alarm: { type: Object, required: true } });
defineEmits(['close']);
</script>
