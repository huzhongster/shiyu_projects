/**
 * 客户端全局常量。
 *
 * BASE_URL 换成本机局域网 IP（后端必须 `--host 0.0.0.0`），真机才能连通；
 * 开发者工具里请勾选「不校验合法域名、web-view、TLS 版本」。
 */
const ENV = 'dev' // 'dev' | 'lan' | 'prod'

const BASE_URLS = {
  dev: 'http://127.0.0.1:8030/api/v1',
  lan: 'http://192.168.1.10:8030/api/v1',
  prod: 'https://demo.example.com/api/v1',
}

module.exports = {
  ENV,
  BASE_URL: BASE_URLS[ENV],

  /** 默认租户编码（登录页可改） */
  TENANT_CODE: 'F001',

  /**
   * 设备标识。写进 `X-Device` 头，最终落库成报工单的 `device` 字段，
   * 取值必须是后端 DEVICE_LABELS 的键：WEB / MOBILE / PDA / KIOSK / SCREEN / API。
   */
  DEVICE: 'MOBILE',

  /** 单次录音上限（后端 voice_asr_max_seconds=60，这里留 2s 余量） */
  MAX_RECORD_MS: 58000,

  /** 录音采样参数：RTASR 只吃 16k/16bit/单声道裸 PCM */
  SAMPLE_RATE: 16000,

  /** 16k×16bit×单声道 = 32000 B/s，用于自检录音是否被降采样 */
  BYTES_PER_SECOND: 32000,

  REQUEST_TIMEOUT: 15000,
  UPLOAD_TIMEOUT: 25000,
}
