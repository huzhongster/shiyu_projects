import { onBeforeUnmount, ref } from 'vue';

/**
 * 轮询快照：同一时刻只允许一个在途请求；代次号丢弃过期响应。
 * fetcher 由调用方传入，内部读当前 cursor / 模式，所以轮询总能拿到最新参数。
 */
export function useTsStream(fetcher, { interval = 2000 } = {}) {
  const snapshot = ref(null);
  const error = ref('');
  const busy = ref(false);
  const stale = ref(false);
  let timer = 0;
  let seq = 0;
  let stopped = false;

  async function poll() {
    if (stopped || busy.value) return;
    const mine = ++seq;
    busy.value = true;
    try {
      const data = await fetcher();
      if (mine !== seq || stopped) return;
      snapshot.value = data;
      stale.value = !!(data && (data.stale || data.available === false));
      error.value = '';
    } catch (e) {
      if (mine !== seq || stopped) return;
      error.value = e && e.message ? e.message : String(e);
    } finally {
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
