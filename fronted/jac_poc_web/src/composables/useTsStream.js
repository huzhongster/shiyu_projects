import { onBeforeUnmount, ref } from 'vue';

/**
 * 轮询快照：同一时刻只允许一个在途请求；代次号丢弃过期响应。
 * fetcher 由调用方传入，内部读当前 cursor / 模式，所以轮询总能拿到最新参数。
 *
 * poll(...args) 会把参数透传给 fetcher（例如手动刷新传 { refresh: 1 } 跳过
 * 服务端 2s 缓存）。若此时恰有轮询在途：无参调用直接跳过；带参调用会等在途
 * 请求结束后再补发一次，保证「点刷新」一定拿到新结果。
 */
export function useTsStream(fetcher, { interval = 2000 } = {}) {
  const snapshot = ref(null);
  const error = ref('');
  const busy = ref(false);
  const stale = ref(false);
  let timer = 0;
  let seq = 0;
  let stopped = false;
  let inflight = null;

  async function poll(...args) {
    if (stopped) return;
    if (busy.value) {
      if (!args.length) return;
      try {
        await inflight;
      } catch (e) {
        /* 在途请求失败由它自己的轮询处理 */
      }
      if (stopped) return;
      if (busy.value) return;
      return poll(...args);
    }
    const mine = ++seq;
    busy.value = true;
    try {
      inflight = Promise.resolve(fetcher(...args));
      const data = await inflight;
      if (mine !== seq || stopped) return;
      snapshot.value = data;
      stale.value = !!(data && (data.stale || data.available === false));
      error.value = '';
    } catch (e) {
      if (mine !== seq || stopped) return;
      error.value = e && e.message ? e.message : String(e);
    } finally {
      inflight = null;
      if (mine === seq) busy.value = false;
    }
  }

  function start() {
    if (timer) return;
    stopped = false;
    poll();
    timer = window.setInterval(poll, interval);
  }

  function stop() {
    if (timer) {
      window.clearInterval(timer);
      timer = 0;
    }
  }

  onBeforeUnmount(() => {
    stopped = true;
    seq += 1;
    stop();
  });

  return { snapshot, error, busy, stale, poll, start, stop };
}
