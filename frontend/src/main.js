import { createApp } from 'vue';
import ElementPlus from 'element-plus';
import App from './App.vue';
import router from './router';
import i18n, { initLocale } from './i18n';
import * as Icons from './components/ui/icons';
import { loadDeviceCatalog } from './config/diecast';

// 样式引入顺序是**有语义的**（详见 src/styles/index.scss 的头部说明）：
//   1) EP 自带 :root 变量  2) 华翔设计令牌  3) 把 --el-* 桥接到 --c-* 的桥接层
import 'element-plus/dist/index.css';
import './assets/css/dashboard.css';
import './styles/index.scss';

// 首屏先把 <html lang> 与 <title> 对齐用户上次选择的语言，避免挂载后闪一下
initLocale();

const app = createApp(App);

// Element Plus 全量注册：组件、指令（v-loading）、以及 ElMessage/ElMessageBox 的
// 样式与全局配置。组件内建文案的语言包不在这里定，而是由 App.vue 的
// <el-config-provider> 绑定当前 i18n 语言 —— 切换语言时分页器/日期面板的文案
// 会立刻跟着变。
app.use(ElementPlus, { size: 'default', zIndex: 2000 });
app.use(router);
app.use(i18n);

// 图标按白名单全局注册（见 components/ui/icons.js 的注释，不做整包注册）
for (const [name, comp] of Object.entries(Icons)) {
  app.component(name, comp);
}

// 设备目录是各业务页共用的基础数据：先加载再挂载，避免首屏页面在
// `DIECAST_DEVICES` 还是空数组时发出 0 个点位请求；接口失败也允许应用启动，
// 页面会显示真实错误而不是白屏。
const bootstrap = async () => {
  try {
    await loadDeviceCatalog();
  }
  catch (error) {
    console.warn('[device-catalog] 设备清单加载失败', error);
  }
  app.mount('#app');
};

void bootstrap();
