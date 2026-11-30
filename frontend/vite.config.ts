import { fileURLToPath, URL } from 'node:url'
import path from 'node:path'
import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'
import ElementPlus from 'unplugin-element-plus/vite'

export default ({ mode }: { mode: string }) => {
  const env = loadEnv(mode, path.resolve(process.cwd(), 'env'))
  const port = Number.parseInt(env.VITE_PORT || '3000', 10)
  const enableProxy = env.VITE_PROXY === 'true'
  // 代理目标与 axios 的 API_BASE 分离：开发时 API_BASE 留空（浏览器同源访问 3000），
  // 由 vite 服务端转发到 VITE_PROXY_TARGET；缺省时回落到 API_BASE / 旧默认 8020。
  const serverBaseUrl = env.VITE_PROXY_TARGET || env.VITE_SERVER_BASEURL || 'http://127.0.0.1:8020'

  /**
   * 长城后端所有对外前缀（路由里**已包含** `/api`，因此不能再去掉前缀）：
   * `/api/*`  /chat  /chat/stream  /conversations/*  /download  /health
   * 原 `/dev` 前缀剥离代理已删除 —— 那是旧项目把 /api 藏在 /dev 后面的写法。
   */
  const PROXY_PATHS = ['/api', '/chat', '/conversations', '/download', '/health']

  const proxy = enableProxy
    ? Object.fromEntries(PROXY_PATHS.map((prefix) => [prefix, {
        target: serverBaseUrl,
        changeOrigin: true,
        ws: prefix === '/chat',
      }]))
    : undefined

  return defineConfig({
    base: './',
    plugins: [vue(), ElementPlus({})],
    envDir: './env',
    resolve: {
      alias: {
        '@': fileURLToPath(new URL('./src', import.meta.url)),
      },
    },
    server: {
      host: '0.0.0.0',
      open: true,
      port,
      proxy,
    },
    build: {
      sourcemap: env.VITE_SHOW_SOURCEMAP === 'true',
      target: 'es6',
      outDir: mode === 'production' ? 'dist/product' : 'dist/test',
      assetsDir: 'assets',
      rollupOptions: {
        output: {
          entryFileNames: 'assets/js/[name]-[hash].js',
          chunkFileNames: 'assets/js/[name]-[hash].js',
          assetFileNames: (assetInfo: any) => {
            const name = assetInfo.name || ''
            const extType = name.split('.').pop() || ''

            if (/png|jpe?g|svg|gif|tiff|bmp|ico/i.test(extType)) {
              return 'static/images/[name]-[hash][extname]'
            }
            if (/woff|woff2|eot|ttf|otf/i.test(extType)) {
              return 'static/fonts/[name]-[hash][extname]'
            }
            if (/css|scss|less/i.test(extType)) {
              return 'assets/css/[name]-[hash][extname]'
            }
            return 'static/[ext]/[name]-[hash].[ext]'
          },
        },
      },
      minify: 'esbuild',
      emptyOutDir: true,
    },
  })
}
