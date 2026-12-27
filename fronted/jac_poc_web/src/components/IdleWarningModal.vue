<template>
  <div v-if="idleState.visible" class="idle-mask" role="dialog" aria-modal="true" aria-label="会话即将超时">
    <div class="idle-card">
      <h2>会话即将超时</h2>
      <p>您已长时间未操作，会话将在 <strong>{{ idleState.remainingSeconds }}</strong> 秒后自动结束。</p>
      <div class="idle-actions">
        <button type="button" class="primary" @click="continueSession">继续使用</button>
        <button type="button" class="ghost" @click="expireSession">立即退出</button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { continueSession, expireSession, idleState } from '@/auth/idle';
</script>

<style scoped>
.idle-mask { position: fixed; inset: 0; z-index: 9999; display: grid; place-items: center; background: rgba(7, 20, 38, 0.55); }
.idle-card { width: min(420px, calc(100vw - 32px)); padding: 24px; border-radius: 14px; background: #fff; box-shadow: 0 24px 60px rgba(0, 0, 0, 0.35); color: #1f2937; }
.idle-card h2 { margin: 0 0 10px; font-size: 18px; }
.idle-card p { margin: 0 0 18px; line-height: 1.6; }
.idle-actions { display: flex; gap: 10px; justify-content: flex-end; }
.idle-actions button { padding: 8px 16px; border-radius: 8px; border: 1px solid #cbd5e1; cursor: pointer; }
.idle-actions .primary { background: #be123c; border-color: #be123c; color: #fff; }
.idle-actions .ghost { background: #fff; color: #334155; }
</style>
