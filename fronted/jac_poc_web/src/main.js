import { createApp } from 'vue';
import { clearLegacyTokenStorage } from './auth/deviceKey';
import App from './App.vue';
import router from './router';
import i18n, { initLocale } from './i18n';
import './assets/css/dashboard.css';
import './assets/css/tsanomaly.css';

clearLegacyTokenStorage();

// 首屏先把 <html lang> 与 <title> 对齐用户上次选择的语言，避免挂载后闪一下
initLocale();

const app = createApp(App);
app.use(router);
app.use(i18n);
app.mount('#app');
