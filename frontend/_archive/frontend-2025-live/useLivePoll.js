/**
 * `useLivePoll` —— 一个够用的轮询器（不引三方库）。
 *
 * 为什么是轮询而不是推送：后端没有 WebSocket / SSE 数据通道，`Pack_*` 是别人的
 * 生产库，我们没有写入权和 CDC。所以「实时」= 定时拉一次 + 后端 1.5s 单飞缓存。
 *
 * 九条行为都是踩过的坑，改之前先看注释：
 *
 * 1. **单飞**：上一轮还在飞就把它 abort 掉，直接发新一轮。轮询不需要排队，
 *    排队只会让界面越来越滞后；
 * 2. **序号兜底**：`seq` 每次请求自增，晚到的旧结果直接丢弃（abort 不一定能
 *    赶在 `await` 返回之前生效）；
 * 3. **保留上一份好数据**：失败时只写 `error`，不动 `data`。库抖动 / 后端重启
 *    时界面不该整屏变空，而应显示旧数据 + 一条「取数失败」提示；
 * 4. **`loading` 只在首帧为 true**：后续轮询是静默的，否则每 5 秒闪一次骨架；
 * 5. **`tickCount` 每次成功 +1**：演示库的数据是冻结的（`anchor.is_stale` 恒为
 *    true），界面上唯一能证明「还在刷」的就是这个计数，所以它必须准；
 * 6. **切走暂停**：`visibilitychange` 隐藏时停止并把在飞请求 abort，回来时立刻
 *    补一次（不是等一个间隔），否则用户切回来会看到几秒前的旧数据；
 * 7. **手动暂停优先**：用户点了暂停，切到后台再回来不会自动恢复；
 * 8. **卸载即清理**：`onBeforeUnmount` 停定时器 + abort + 摘监听，不留野定时器；
 * 9. **间隔持久化**：写在 `localStorage['hx.live.interval']`，只接受 3/5/10/30s，
 *    其它值吸附到最近档位。
 */
import { onBeforeUnmount, ref } from 'vue';
import { isCancelled } from '../api/http';
import { DEFAULT_INTERVAL, INTERVALS } from '../api/live';

const STORAGE_KEY = 'hx.live.interval';

/** 把任意输入吸附到最近的合法档位 */
export function normalizeInterval(ms) {
  const n = Number(ms);
  if (!Number.isFinite(n) || n <= 0) return DEFAULT_INTERVAL * 1000;
  let best = INTERVALS[0];
  for (const item of INTERVALS) {
    if (Math.abs(item * 1000 - n) < Math.abs(best * 1000 - n)) best = item;
  }
  return best * 1000;
}

function readStoredInterval() {
  try {
    return normalizeInterval(window.localStorage.getItem(STORAGE_KEY));
  } catch {
    return DEFAULT_INTERVAL * 1000;
  }
}

function writeStoredInterval(ms) {
  try {
    window.localStorage.setItem(STORAGE_KEY, String(Math.round(ms / 1000)));
  } catch {
    /* 隐私模式下 localStorage 会抛，忽略即可 */
  }
}

/**
 * @param {(ctx: {signal: AbortSignal, manual: boolean}) => Promise<any>} fetcher
 *   取数函数。**必须**把 `signal` 透传给 http 层，否则单飞失效。
 * @param {{intervalMs?: number, immediate?: boolean, pauseOnHidden?: boolean}} [opts]
 * @returns {{
 *   data: import('vue').Ref<any>, error: import('vue').Ref<any>,
 *   loading: import('vue').Ref<boolean>, lastOkAt: import('vue').Ref<Date|null>,
 *   tickCount: import('vue').Ref<number>, intervalMs: import('vue').Ref<number>,
 *   paused: import('vue').Ref<boolean>, failures: import('vue').Ref<number>,
 *   refresh: () => Promise<void>, pause: () => void, resume: () => void,
 *   setInterval: (ms: number) => void, stop: () => void,
 * }}
 */
export function useLivePoll(fetcher, opts = {}) {
  const {
    intervalMs: initialInterval = readStoredInterval(),
    immediate = true,
    pauseOnHidden = true,
  } = opts;

  const data = ref(null);
  const error = ref(null);
  const loading = ref(false);
  const lastOkAt = ref(null);
  const tickCount = ref(0);
  const failures = ref(0);
  const intervalMs = ref(normalizeInterval(initialInterval));
  const paused = ref(false);

  let timer = null;
  let ctrl = null;
  let seq = 0;
  let inFlight = false;
  let disposed = false;
  /** 是不是「因为切到后台才暂停」——是的话切回来才自动恢复 */
  let autoPaused = false;

  function stopTimer() {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  }

  /** 递归 setTimeout 而不是 setInterval：慢请求不会把队列堆起来 */
  function startTimer() {
    stopTimer();
    if (disposed || paused.value) return;
    timer = setTimeout(async () => {
      await run();
      if (!disposed && !paused.value) startTimer();
    }, intervalMs.value);
  }

  async function run({ manual = false } = {}) {
    if (disposed) return;
    if (inFlight && ctrl) ctrl.abort(); // 单飞：掐掉上一轮
    const mySeq = ++seq;
    ctrl = new AbortController();
    inFlight = true;
    if (tickCount.value === 0) loading.value = true; // 只有首帧显示骨架
    try {
      const payload = await fetcher({ signal: ctrl.signal, manual });
      if (disposed || mySeq !== seq) return; // 过期结果
      data.value = payload;
      error.value = null;
      failures.value = 0;
      lastOkAt.value = new Date();
      tickCount.value += 1;
    } catch (err) {
      // 取消不是错误：调用方主动 abort 的结果一律静默丢弃
      if (disposed || mySeq !== seq || isCancelled(err)) return;
      failures.value += 1;
      error.value = err; // 注意：不清空 data
    } finally {
      if (mySeq === seq) {
        inFlight = false;
        loading.value = false;
      }
    }
  }

  /** 立刻刷新一次，并把定时器重置成「从现在起再等一个间隔」 */
  async function refresh() {
    await run({ manual: true });
    startTimer();
  }

  function pause() {
    paused.value = true;
    autoPaused = false;
    stopTimer();
    if (ctrl) ctrl.abort();
  }

  function resume() {
    paused.value = false;
    autoPaused = false;
    refresh();
  }

  function setInterval_(ms) {
    intervalMs.value = normalizeInterval(ms);
    writeStoredInterval(intervalMs.value);
    startTimer();
  }

  function onVisibility() {
    if (!pauseOnHidden || disposed) return;
    if (document.hidden) {
      if (!paused.value) {
        paused.value = true;
        autoPaused = true;
      }
      stopTimer();
      if (ctrl) ctrl.abort();
      return;
    }
    if (autoPaused) {
      autoPaused = false;
      paused.value = false;
      refresh(); // 切回来立刻补一次，不等一个间隔
    }
  }

  if (pauseOnHidden && typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', onVisibility);
  }

  onBeforeUnmount(() => {
    disposed = true;
    stopTimer();
    if (ctrl) ctrl.abort();
    if (pauseOnHidden && typeof document !== 'undefined') {
      document.removeEventListener('visibilitychange', onVisibility);
    }
  });

  // 首帧要立刻取，不能等一个间隔：用户点进来就该看到数据
  if (immediate) refresh();

  return {
    data,
    error,
    loading,
    lastOkAt,
    tickCount,
    failures,
    intervalMs,
    paused,
    refresh,
    pause,
    resume,
    setInterval: setInterval_,
    stop: stopTimer,
  };
}
