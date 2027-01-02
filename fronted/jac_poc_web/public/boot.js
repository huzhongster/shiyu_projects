// 首屏语言在业务 JS 包加载前就要生效：读 localStorage 决定 <html lang>、标题与加载文案。
// 独立成文件（而不是内联在 index.html）是为了让 CSP 可以保持 script-src 'self'。
(function () {
  try {
    var en = String(localStorage.getItem('appLanguage') || '').toLowerCase().indexOf('en') === 0;
    if (en) {
      document.documentElement.lang = 'en-US';
      document.title = 'Industrial Chain Collaborative Manufacturing & Quality Control Platform · Zunjie V800 POC';
      var boot = document.getElementById('boot-loading');
      if (boot) boot.textContent = boot.getAttribute('data-en');
    }
  } catch (e) { /* 隐私模式忽略 */ }
})();
