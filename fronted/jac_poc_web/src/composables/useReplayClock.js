import { onBeforeUnmount, ref } from 'vue';

/**
 * 回放时钟：cursor 是「数据时间」的右端点，按倍速前进。
 *
 * 用 200ms 定时器而不是 rAF：光标不动时也要让页面保持响应，
 * 且图表刷新另有节流，不需要每帧推进。
 */
export function useReplayClock({ initial = Date.now(), speed = 60, playing = false } = {}) {
  const cursor = ref(Number(initial) || Date.now());
  const speedRef = ref(Number(speed) || 60);
  const playingRef = ref(!!playing);
  const minMs = ref(null);
  const maxMs = ref(null);
  let timer = 0;
  let last = 0;

  const clamp = (ms) => {
    let next = Number(ms);
    if (!Number.isFinite(next)) next = cursor.value;
    if (minMs.value != null) next = Math.max(next, minMs.value);
    if (maxMs.value != null) next = Math.min(next, maxMs.value);
    return next;
  };

  function tick() {
    const now = Date.now();
    const dt = Math.min(1, Math.max(0, (now - last) / 1000));
    last = now;
    if (!playingRef.value) return;
    let next = cursor.value + dt * speedRef.value * 1000;
    if (maxMs.value != null && next >= maxMs.value) {
      next = maxMs.value;
      playingRef.value = false;
    }
    cursor.value = next;
  }

  function start() {
    if (timer) return;
    last = Date.now();
    timer = window.setInterval(tick, 200);
  }

  function stop() {
    if (!timer) return;
    window.clearInterval(timer);
    timer = 0;
  }

  function setBounds(min, max) {
    minMs.value = min == null ? null : Number(min);
    maxMs.value = max == null ? null : Number(max);
    cursor.value = clamp(cursor.value);
  }

  function seek(ms) {
    cursor.value = clamp(ms);
    last = Date.now();
  }

  function toggle() {
    playingRef.value = !playingRef.value;
    last = Date.now();
  }

  function setSpeed(value) {
    speedRef.value = Number(value) || 60;
    last = Date.now();
  }

  onBeforeUnmount(stop);

  return {
    cursor,
    speed: speedRef,
    playing: playingRef,
    minMs,
    maxMs,
    start,
    stop,
    seek,
    toggle,
    setSpeed,
    setBounds,
  };
}
