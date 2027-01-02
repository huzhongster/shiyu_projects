/**
 * vite.5174.config.mjs —— 第二实例（5174）专用配置。
 *
 * 认证改造后，浏览器必须通过 HTTPS 打开页面才具备安全上下文，才能生成
 * WebCrypto 设备密钥。证书优先取环境变量，否则使用宿主机部署证书：
 *   VITE_HTTPS_CERT / VITE_HTTPS_KEY
 *   /etc/ssl/jac-auth/fullchain.pem + privkey.pem
 *
 * 代理必须转发 X-Forwarded-Proto=https，否则后端会按明文请求拒绝登录。
 */
import fs from 'node:fs';
import { defineConfig, mergeConfig } from 'vite';
import base from './vite.config.js';

const certPath = process.env.VITE_HTTPS_CERT || '/etc/ssl/jac-auth/fullchain.pem';
const keyPath = process.env.VITE_HTTPS_KEY || '/etc/ssl/jac-auth/privkey.pem';
const hasTls = fs.existsSync(certPath) && fs.existsSync(keyPath);
const httpsOptions = hasTls
  ? { cert: fs.readFileSync(certPath), key: fs.readFileSync(keyPath) }
  : undefined;

if (!httpsOptions) {
  console.warn(
    `[vite:5174] 未找到 TLS 证书（${certPath} / ${keyPath}），`
    + '将以 HTTP 启动；登录页无法生成设备密钥。',
  );
}

const apiTarget = process.env.VITE_API_TARGET || 'http://127.0.0.1:8012';

export default mergeConfig(
  base,
  defineConfig({
    // 不要用 .vite 这类点号目录：部分运行环境的 HTTP 层会拦截路径中的隐藏目录段，
    // 导致 /node_modules/.vite-5174/deps/*.js 返回 404，页面上一直停在“加载中”。
    cacheDir: 'node_modules/vite-cache-5174',
    server: {
      port: 5174,
      strictPort: true,
      host: '0.0.0.0',
      allowedHosts: true,
      https: httpsOptions,
      proxy: {
        '/api': {
          target: apiTarget,
          // 保留浏览器 Host，后端 Origin 校验才能与页面同源匹配
          changeOrigin: false,
          configure(proxy) {
            proxy.on('proxyReq', (proxyReq, req) => {
              proxyReq.setHeader('X-Forwarded-Proto', httpsOptions ? 'https' : 'http');
              const remote = (req.socket && req.socket.remoteAddress) || '';
              const prior = req.headers['x-forwarded-for'];
              if (remote) {
                proxyReq.setHeader('X-Forwarded-For', prior ? `${prior}, ${remote}` : remote);
                proxyReq.setHeader('X-Real-IP', remote);
              }
            });
          },
        },
      },
    },
  }),
);
