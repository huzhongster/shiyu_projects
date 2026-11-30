import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ElementPlus from 'element-plus'
import zhCnLocale from 'element-plus/es/locale/lang/zh-cn.mjs'
import * as ElementPlusIconsVue from '@element-plus/icons-vue'
import App from './App.vue'
import router from '@/router'
import { applyLanguage, i18n } from '@/i18n'
import { appStore } from '@/store'
import type { Language } from 'element-plus/es/locale'
import 'element-plus/dist/index.css'
import './assets/css/index.scss'

const app = createApp(App)
const pinia = createPinia()
const zhCn = zhCnLocale as unknown as Language

app.use(pinia)
app.use(router)
app.use(i18n)
app.use(ElementPlus, {
  locale: zhCn,
})

for (const [key, component] of Object.entries(ElementPlusIconsVue)) {
  app.component(key, component)
}

// 词条只来自静态 `public/data/languages.json`（后端无 `/api/languages`）。
// 加载失败不阻塞挂载：fallbackLocale 会回退到 key 本身。
void applyLanguage(appStore.language).catch((error) => {
  console.error('[main] Failed to load i18n messages:', error)
})

app.mount('#app')
