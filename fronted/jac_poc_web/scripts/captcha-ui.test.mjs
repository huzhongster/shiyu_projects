import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const here = path.dirname(fileURLToPath(import.meta.url));
const loginVue = fs.readFileSync(path.resolve(here, '../src/views/Login.vue'), 'utf8');

test('验证码输入禁止自动填写并使用服务端长度', () => {
  for (const attr of [
    'name="captchaAnswer"',
    'autocomplete="off"',
    'autocorrect="off"',
    'autocapitalize="characters"',
    'spellcheck="false"',
    'data-lpignore="true"',
    'data-1p-ignore="true"',
    'data-bwignore="true"',
    'data-dashlane-ignore="true"',
    'aria-autocomplete="none"',
    'data-form-type="other"',
    ':maxlength="captcha.length"',
  ]) {
    assert.ok(loginVue.includes(attr), `缺少 ${attr}`);
  }
  const captchaTag = loginVue.slice(loginVue.indexOf('name="captchaAnswer"') - 300, loginVue.indexOf('name="captchaAnswer"') + 600);
  assert.ok(!captchaTag.includes('inputmode="numeric"'));
  assert.ok(loginVue.includes('captcha.length = Number(data.length)'));
});
