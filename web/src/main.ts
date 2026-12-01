import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import router from './router'
import { setNavigator } from '@/services/routerBridge'
import '@/services'
import './styles/tokens.css'
import './styles/base.css'

const app = createApp(App)

// 任何未捕获的渲染/生命周期异常都打到控制台，避免整页静默白屏
app.config.errorHandler = (error, _instance, info) => {
  console.error('[应用异常]', info, error)
}

app.use(createPinia())
app.use(router)

// 懒加载页面/路由守卫抛错时，至少留下可诊断的信息
router.onError((error) => {
  console.error('[路由加载失败]', error)
})

setNavigator(
  (path) => void router.push(path),
  () => window.history.back(),
)

app.mount('#app')
