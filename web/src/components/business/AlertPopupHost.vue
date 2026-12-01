<script setup lang="ts">
/**
 * 右下角告警弹窗宿主：把 `app/alerts.ts` 里的队列渲染成卡片栈。
 *
 * 设计原则（管理端驾驶舱）：
 * - 最多 3 条，新的在最上面，不铺满屏幕；
 * - 每条给两个动作：「去处理」跳业务页、「知道了」标记已读并收起；
 * - 级别用色条 + 图标区分，不用大面积红底（避免整屏都在报警）；
 * - `prefers-reduced-motion` 下关闭入场动画。
 */
import { useRouter } from 'vue-router'

import { ackAlert, alertQueue, dismissAlert } from '@/app/alerts'

const router = useRouter()

const LEVEL_META: Record<string, { label: string; icon: string; tone: string }> = {
  ERROR: { label: '严重', icon: '⚠', tone: 'error' },
  CRITICAL: { label: '严重', icon: '⚠', tone: 'error' },
  HIGH: { label: '高', icon: '⚠', tone: 'error' },
  WARN: { label: '预警', icon: '!', tone: 'warn' },
  INFO: { label: '提示', icon: 'i', tone: 'info' },
}

const FALLBACK_META = { label: '提示', icon: 'i', tone: 'info' }

function meta(level: string): { label: string; icon: string; tone: string } {
  return LEVEL_META[String(level ?? '').toUpperCase()] ?? FALLBACK_META
}

async function goHandle(id: number, link: string | null): Promise<void> {
  await ackAlert(id)
  if (link) void router.push(link)
}
</script>

<template>
  <Teleport to="body">
    <div v-if="alertQueue.length" class="alert-host" role="region" aria-label="风险告警">
      <TransitionGroup name="alert-card">
        <article
          v-for="item in alertQueue"
          :key="item.id"
          class="alert-card"
          :class="`is-${meta(item.level).tone}`"
        >
          <div class="alert-card__bar" aria-hidden="true" />
          <div class="alert-card__body">
            <div class="alert-card__head">
              <span class="alert-card__icon" aria-hidden="true">{{ meta(item.level).icon }}</span>
              <span class="alert-card__badge">{{ meta(item.level).label }}</span>
              <strong class="alert-card__title">{{ item.title }}</strong>
              <button
                class="alert-card__close"
                type="button"
                aria-label="收起提醒"
                @click="dismissAlert(item.id)"
              >×</button>
            </div>
            <p v-if="item.content" class="alert-card__text">{{ item.content }}</p>
            <div class="alert-card__actions">
              <button class="alert-card__btn" type="button" @click="ackAlert(item.id)">知道了</button>
              <button
                v-if="item.link"
                class="alert-card__btn alert-card__btn--primary"
                type="button"
                @click="goHandle(item.id, item.link)"
              >去处理</button>
            </div>
          </div>
        </article>
      </TransitionGroup>
    </div>
  </Teleport>
</template>

<style scoped>
.alert-host {
  position: fixed;
  right: var(--sp-5);
  bottom: var(--sp-5);
  z-index: 900;
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
  width: min(360px, calc(100vw - var(--sp-5) * 2));
  pointer-events: none;
}

.alert-card {
  display: flex;
  overflow: hidden;
  background: var(--surface-1, #fff);
  border: 1px solid var(--line-1, #e8e2dc);
  border-radius: 12px;
  box-shadow: 0 12px 32px rgba(26, 16, 8, 0.16);
  pointer-events: auto;
}

.alert-card__bar {
  width: 4px;
  flex: none;
  background: var(--brand-500, #f2681f);
}

.alert-card.is-warn .alert-card__bar {
  background: #e8a33d;
}

.alert-card.is-info .alert-card__bar {
  background: var(--brand-500, #f2681f);
}

.alert-card__body {
  flex: 1;
  min-width: 0;
  padding: 10px 12px 12px;
}

.alert-card__head {
  display: flex;
  align-items: center;
  gap: 6px;
}

.alert-card__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: #fdecea;
  color: #c0392b;
  font-size: 11px;
  font-weight: 700;
  flex: none;
}

.alert-card.is-warn .alert-card__icon {
  background: #fdf3e2;
  color: #b97b16;
}

.alert-card__badge {
  padding: 0 6px;
  border-radius: 999px;
  background: rgba(242, 104, 31, 0.12);
  color: var(--brand-600, #d4550f);
  font-size: 11px;
  line-height: 18px;
  flex: none;
}

.alert-card__title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  color: var(--text-1, #2b211a);
  font-size: 13px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.alert-card__close {
  flex: none;
  width: 20px;
  height: 20px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--text-3, #998e85);
  font-size: 15px;
  line-height: 1;
  cursor: pointer;
}

.alert-card__close:hover {
  background: rgba(26, 16, 8, 0.06);
}

.alert-card__text {
  margin: 6px 0 0;
  color: var(--text-2, #6b5f56);
  font-size: 12px;
  line-height: 1.5;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.alert-card__actions {
  display: flex;
  justify-content: flex-end;
  gap: var(--sp-2);
  margin-top: 10px;
}

.alert-card__btn {
  padding: 4px 12px;
  border: 1px solid var(--line-1, #e8e2dc);
  border-radius: 8px;
  background: var(--surface-1, #fff);
  color: var(--text-1, #2b211a);
  font-size: 12px;
  cursor: pointer;
}

.alert-card__btn:hover {
  border-color: var(--brand-500, #f2681f);
  color: var(--brand-600, #d4550f);
}

.alert-card__btn--primary {
  border-color: var(--brand-500, #f2681f);
  background: var(--brand-500, #f2681f);
  color: #fff;
}

.alert-card__btn--primary:hover {
  color: #fff;
  filter: brightness(1.05);
}

.alert-card-enter-active,
.alert-card-leave-active {
  transition: opacity 0.2s ease, transform 0.2s ease;
}

.alert-card-enter-from,
.alert-card-leave-to {
  opacity: 0;
  transform: translateY(8px);
}

@media (prefers-reduced-motion: reduce) {
  .alert-card-enter-active,
  .alert-card-leave-active {
    transition: none;
  }
}
</style>
