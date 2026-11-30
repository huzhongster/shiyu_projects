import { defineConfig } from 'vite';
import vue from '@vitejs/plugin-vue';
import { fileURLToPath, URL } from 'node:url';

/**
 * 华翔 · 峰梅 MES 数据智能体 前端（Vite dev 配置）
 *
 * 后端（FastAPI）默认在 127.0.0.1:8021（见 server.py / .env 的 MES_PORT），
 * 前端只认同源路径；换后端地址改环境变量 HX_BACKEND 或下面 BACKEND：
 *   /health        健康检查（非信封）
 *   /chat/*        SSE 问答 + 会话列表
 *   /api/v1/*      字典 / 工具 / SQL / 取数包 / 技能 / 子代理
 *   /download/*    预留的文件下载通道
 */
const BACKEND = process.env.HX_BACKEND || 'http://127.0.0.1:8021';

/** 统一代理项：SSE 需要保持流式，不要缓冲 */
const proxyTo = (target) => ({ target, changeOrigin: true, ws: false });

export default defineConfig({
  plugins: [vue()],
  base: './',
  resolve: {
    alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
  },
  // 与同机运行的 Jac 前端共用一个 node_modules 时，必须各自独立的
  // 预构建缓存，否则会互相把 deps 优化掉 →「504 Outdated Optimize Dep」白屏
  cacheDir: 'node_modules/.vite-hx',
  css: {
    preprocessorOptions: {
      // Vite 5 默认走 sass 的 legacy JS API（Dart Sass 2.0 会移除它，构建时
      // 每次刷一条 DEPRECATION WARNING）。显式用现代编译器，警告消失且更快。
      // 组件里可以写 `@use '@/styles/mixins' as *;` —— Vite 的 sass importer
      // 会按自己的 alias 规则解析（与 JS 里的 `@/` 一致）。
      scss: { api: 'modern-compiler' },
    },
  },
  server: {
    port: 5175,
    // 0.0.0.0 而不是 127.0.0.1：浏览器可能在别的机器上（远程开发机 / 端口转发），
    // 绑回环地址会让转发后的页面白屏。
    host: '0.0.0.0',
    // 反向代理用域名/公网 IP 访问时 Vite 会因 Host 头校验返回 403，这里放开（仅 dev 生效）
    allowedHosts: true,
    strictPort: false,
    proxy: {
      '/health': proxyTo(BACKEND),
      '/chat': proxyTo(BACKEND),
      '/api': proxyTo(BACKEND),
      '/download': proxyTo(BACKEND),
    },
  },
  build: {
    outDir: 'dist',
    chunkSizeWarningLimit: 1500,
    rollupOptions: {
      output: {
        // 按「第三方库的用途」分块，而不是逐个包名列举：Element Plus 依赖一大票
        // 小包（dayjs / lodash-es / @vueuse / @popperjs / async-validator …），
        // 逐个列举永远漏。函数式判断能保证它们全部落到 element-plus 这一块，
        // 用户升级 EP 时只失效这一个文件。
        manualChunks(id) {
          if (!id.includes('node_modules')) return undefined;
          if (id.includes('element-plus') || id.includes('@element-plus')) return 'element-plus';
          if (id.includes('echarts') || id.includes('zrender')) return 'echarts';
          return 'vendor';
        },
      },
    },
  },
});
