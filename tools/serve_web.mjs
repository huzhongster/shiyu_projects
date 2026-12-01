// 开发用 Vite 启动器（远程 / 端口转发环境专用）
//
// 背景：Vite 5.4.12+ 引入了 `server.allowedHosts` 安全限制，默认只接受
// localhost / 127.0.0.1 的 Host 头。在 VS Code Remote、Codespaces、dev tunnels
// 等场景下，浏览器访问的是 `https://xxxx-5199.devtunnels.ms` 这类域名，
// Host 头不匹配 → Vite 直接返回 403「Blocked request. This host is not allowed.」
// → 页面白屏（HTML 都没拿到）。
//
// 本文件放在 web/ 之外，通过程序化 API 覆盖 allowedHosts，从而不修改 web/ 下的任何文件。
//
// 用法：node tools/serve_web.mjs          # 默认 127.0.0.1:5199
//       PORT=5200 node tools/serve_web.mjs
import { fileURLToPath } from 'node:url';

const webRoot = fileURLToPath(new URL('../web/', import.meta.url));
const viteEntry = new URL('../web/node_modules/vite/dist/node/index.js', import.meta.url);

const { createServer } = await import(viteEntry.href);

const port = Number(process.env.PORT || 5199);

// 同一份代码同时起多个端口时，必须各自使用独立的依赖预构建缓存目录，
// 否则两个 Vite 实例会争抢 node_modules/.vite，导致偶发
// 「504 Outdated Optimize Dep」→ 页面白屏。
const cacheDir = process.env.WEB_CACHE_DIR
  ? fileURLToPath(new URL(`../web/${process.env.WEB_CACHE_DIR}/`, import.meta.url))
  : undefined;

// 监听地址：默认只监听回环，公网/局域网直连时用 HOST=0.0.0.0。
const host = process.env.HOST || '127.0.0.1';

// HMR 走 WebSocket：若浏览器访问的端口与 dev server 端口不一致
// （经反向代理/网关映射），需要显式告诉客户端连哪个端口。
const hmrPort = process.env.WEB_HMR_PORT ? Number(process.env.WEB_HMR_PORT) : undefined;
const hmrHost = process.env.WEB_HMR_HOST || undefined;

const server = await createServer({
  root: webRoot,
  configFile: fileURLToPath(new URL('../web/vite.config.ts', import.meta.url)),
  ...(cacheDir ? { cacheDir } : {}),
  server: {
    host,
    port,
    strictPort: true,
    // 放行任意 Host 头，使端口转发域名 / 公网 IP 可以正常访问
    allowedHosts: true,
    ...(hmrPort || hmrHost
      ? { hmr: { ...(hmrHost ? { host: hmrHost } : {}), ...(hmrPort ? { clientPort: hmrPort } : {}) } }
      : {}),
  },
});

await server.listen();
server.printUrls();
console.log(`\n[serve_web] root=${webRoot}\n[serve_web] host=${host} port=${port}\n[serve_web] allowedHosts=true（已允许端口转发域名 / 公网 IP）`);
