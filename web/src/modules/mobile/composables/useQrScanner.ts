/**
 * 移动端扫码：优先用摄像头 + `BarcodeDetector`，不可用时优雅降级。
 *
 * 车间现实是「三种设备混着用」：
 * - 安卓 PDA / 新手机：Chrome 支持 `BarcodeDetector`，直接开摄像头连续扫；
 * - iPhone Safari / 老设备：没有该 API，只能用手输或用蓝牙扫码枪；
 * - 扫码枪：本质是键盘输入 + 回车，任何输入框都能用。
 *
 * 因此这里只负责「摄像头这一路」，失败一律回落到 `unsupported`，
 * 由页面渲染手输框，而不是抛错让工人面对白屏。
 */

import { onBeforeUnmount, ref } from 'vue'
import type { Ref } from 'vue'

interface BarcodeDetectorLike {
  detect: (source: CanvasImageSource) => Promise<{ rawValue: string }[]>
}

interface BarcodeDetectorCtor {
  new (options?: { formats?: string[] }): BarcodeDetectorLike
  getSupportedFormats?: () => Promise<string[]>
}

function detectorCtor(): BarcodeDetectorCtor | null {
  const candidate = (window as unknown as { BarcodeDetector?: BarcodeDetectorCtor })
    .BarcodeDetector
  return typeof candidate === 'function' ? candidate : null
}

export interface UseQrScanner {
  /** 当前浏览器是否支持摄像头扫码 */
  supported: Readonly<Ref<boolean>>
  /** 摄像头是否正在扫描 */
  active: Readonly<Ref<boolean>>
  /** 摄像头不可用的原因（用于给工人看的一句话提示） */
  reason: Readonly<Ref<string>>
  videoRef: Ref<HTMLVideoElement | null>
  start: (onCode: (code: string) => void) => Promise<boolean>
  stop: () => void
}

export function useQrScanner(): UseQrScanner {
  const supported = ref(false)
  const active = ref(false)
  const reason = ref('')
  const videoRef = ref<HTMLVideoElement | null>(null)

  let stream: MediaStream | null = null
  let timer: number | undefined
  let detector: BarcodeDetectorLike | null = null

  const Ctor = detectorCtor()
  supported.value = Ctor !== null && Boolean(navigator.mediaDevices?.getUserMedia)
  if (!supported.value) reason.value = '当前设备不支持摄像头扫码，请用手输或用扫码枪'

  function stop(): void {
    if (timer) {
      window.clearInterval(timer)
      timer = undefined
    }
    active.value = false
    if (stream) {
      for (const track of stream.getTracks()) track.stop()
      stream = null
    }
    if (videoRef.value) videoRef.value.srcObject = null
  }

  async function start(onCode: (code: string) => void): Promise<boolean> {
    if (!supported.value || !Ctor) return false
    if (active.value) return true
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: 'environment' },
        audio: false,
      })
      detector = new Ctor({ formats: ['qr_code', 'code_128', 'code_39', 'ean_13'] })
      const video = videoRef.value
      if (!video) return false
      video.srcObject = stream
      video.setAttribute('playsinline', 'true')
      await video.play().catch(() => undefined)
      active.value = true
      reason.value = ''
      timer = window.setInterval(async () => {
        const el = videoRef.value
        if (!el || !detector || el.readyState < 2) return
        try {
          const codes = await detector.detect(el)
          const raw = codes[0]?.rawValue?.trim()
          if (raw) {
            stop()
            onCode(raw)
          }
        } catch {
          /* 单帧识别失败不打断连续扫描 */
        }
      }, 320)
      return true
    } catch (err) {
      stop()
      reason.value = err instanceof Error && err.name === 'NotAllowedError'
        ? '摄像头权限被拒绝，请改用扫码枪或手输'
        : '摄像头不可用，请改用扫码枪或手输'
      return false
    }
  }

  onBeforeUnmount(stop)

  return { supported, active, reason, videoRef, start, stop }
}

export default useQrScanner
