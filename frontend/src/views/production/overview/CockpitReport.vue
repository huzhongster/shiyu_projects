<script setup lang="ts">
/**
 * 生产报告 Hero：规则摘要，不调用大模型。
 *
 * 三段分别对应计划、质量、停机/风险；接口未返回时只说“加载中/不可用”，
 * 不补 0，也不把缺失指标写成正常。
 */
import type { CockpitReport } from './useCockpitData'

defineProps<{
  report: CockpitReport | null
  loading?: boolean
}>()
</script>

<template>
  <section class="cockpit-report">
    <template v-if="report">
      <div class="cockpit-report__head">
        <div>
          <div class="cockpit-report__eyebrow">
            <el-tag size="small" effect="plain" type="primary">规则摘要</el-tag>
            <span>{{ report.title }}</span>
          </div>
          <h3>{{ report.headline }}</h3>
        </div>
        <div class="cockpit-report__badges">
          <el-tag
            v-for="badge in report.badges"
            :key="badge.label"
            size="small"
            :type="badge.type"
            effect="plain"
          >
            {{ badge.label }}
          </el-tag>
        </div>
      </div>

      <div class="cockpit-report__bullets">
        <article v-for="bullet in report.bullets" :key="bullet.label" class="cockpit-report__bullet">
          <span class="cockpit-report__bullet-label">{{ bullet.label }}</span>
          <p>{{ bullet.text }}</p>
        </article>
      </div>

      <div class="cockpit-report__foot">
        <span>窗口：{{ report.windowText }}</span>
        <span>数据截至：{{ report.asOf }}</span>
        <span class="cockpit-report__rule">摘要由后端指标按固定规则生成，不经过大模型</span>
      </div>
    </template>

    <template v-else>
      <div class="cockpit-report__head">
        <div>
          <div class="cockpit-report__eyebrow">
            <el-tag size="small" effect="plain" type="primary">规则摘要</el-tag>
            <span>生产报告</span>
          </div>
          <h3>{{ loading ? '正在读取生产指标…' : '当前周期暂无可用报告' }}</h3>
        </div>
      </div>
      <div class="cockpit-report__skeleton">
        <span v-for="index in 3" :key="index" />
      </div>
    </template>
  </section>
</template>

<style scoped lang="scss">
.cockpit-report {
  position: relative;
  min-width: 0;
  padding: 18px 20px 14px;
  border: 1px solid #dbe7f3;
  border-radius: 10px;
  background:
    radial-gradient(900px 220px at 8% -20%, rgb(47 111 159 / 12%), transparent 70%),
    linear-gradient(135deg, #ffffff 0%, #f8fbff 55%, #f4f9ff 100%);
  box-shadow: 0 4px 16px rgb(47 111 159 / 6%);
  overflow: hidden;
}

.cockpit-report__head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px 20px;
}

.cockpit-report__eyebrow {
  display: flex;
  align-items: center;
  gap: 8px;
  color: #6b7785;
  font-size: 12px;

  h3 {
    margin: 0;
  }
}

.cockpit-report h3 {
  margin: 8px 0 0;
  max-width: 1050px;
  color: #1f2d3d;
  font-size: 19px;
  font-weight: 650;
  line-height: 1.45;
}

.cockpit-report__badges {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.cockpit-report__bullets {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
  margin-top: 14px;
}

.cockpit-report__bullet {
  min-width: 0;
  padding: 10px 12px;
  border: 1px solid rgb(47 111 159 / 12%);
  border-radius: 7px;
  background: rgb(255 255 255 / 78%);

  p {
    margin: 4px 0 0;
    color: #465565;
    font-size: 12px;
    line-height: 1.65;
  }
}

.cockpit-report__bullet-label {
  color: #2f6f9f;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.04em;
}

.cockpit-report__foot {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 18px;
  margin-top: 12px;
  color: #8a96a3;
  font-size: 11px;
}

.cockpit-report__rule {
  margin-left: auto;
  color: #9aa4ad;
}

.cockpit-report__skeleton {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
  margin-top: 14px;

  span {
    height: 54px;
    border-radius: 7px;
    background: linear-gradient(90deg, #f1f5fa 25%, #e5edf6 37%, #f1f5fa 63%);
    background-size: 400% 100%;
    animation: cockpit-shimmer 1.4s ease infinite;
  }
}

@keyframes cockpit-shimmer {
  0% { background-position: 100% 50%; }
  100% { background-position: 0 50%; }
}

@media (max-width: 1100px) {
  .cockpit-report__bullets,
  .cockpit-report__skeleton {
    grid-template-columns: minmax(0, 1fr);
  }

  .cockpit-report__rule {
    margin-left: 0;
  }
}
</style>
