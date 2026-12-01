/**
 * 登录 / 退出（SH-01 + 应用外壳）。
 *
 * 这一组是唯一走真实登录页 UI 的用例；其余 spec 用 `loginAs()` 直接注入会话。
 */
import { ACCOUNTS, expect, gotoApp, seedAnonymous, test } from './fixtures'

test.describe('登录页 SH-01', () => {
  test.beforeEach(async ({ page }) => {
    await seedAnonymous(page)
  })

  test('未登录访问受保护页面会被送到登录页并带上回跳地址', async ({ page }) => {
    await gotoApp(page, '/wo/WO-01')

    await expect(page.getByTestId('login-account')).toBeVisible()
    await expect(page).toHaveURL(/\/sh\/SH-01/)
    expect(new URL(page.url()).searchParams.get('redirect')).toContain('/wo/WO-01')
  })

  test('登录页渲染租户号 / 账号 / 口令三个输入框', async ({ page }) => {
    await gotoApp(page, '/sh/SH-01')

    await expect(page.getByTestId('login-tenant')).toHaveValue('F001')
    await expect(page.getByTestId('login-account')).toHaveValue('')
    await expect(page.getByTestId('login-password')).toHaveValue('')
    await expect(page.getByTestId('login-submit')).toBeDisabled()
  })

  test('口令错误时在页面上给出提示且不跳转', async ({ page }) => {
    await gotoApp(page, '/sh/SH-01')

    await page.getByTestId('login-account').fill(ACCOUNTS.admin.account)
    await page.getByTestId('login-password').fill('wrong-password-123')
    await page.getByTestId('login-submit').click()

    await expect(page.getByTestId('login-error')).toContainText('密码')
    await expect(page).toHaveURL(/\/sh\/SH-01/)
    // 失败后口令框被清空，焦点回到口令框（方便直接重输）
    await expect(page.getByTestId('login-password')).toHaveValue('')
  })

  test('管理员登录成功进入业务页并显示用户菜单', async ({ page, problems }) => {
    await gotoApp(page, '/sh/SH-01')

    await page.getByTestId('login-account').fill(ACCOUNTS.admin.account)
    await page.getByTestId('login-password').fill(ACCOUNTS.admin.password)
    await page.getByTestId('login-submit').click()

    await expect(page).not.toHaveURL(/\/sh\/SH-01/)
    await expect(page.getByTestId('user-menu-trigger')).toBeVisible()
    // 落地页不应停在 403
    await expect(page).not.toHaveURL(/\/forbidden/)
    expect(problems, `页面报错：\n${problems.join('\n')}`).toEqual([])
  })

  test('退出登录清空会话并回到登录页', async ({ page }) => {
    await gotoApp(page, '/sh/SH-01')
    await page.getByTestId('login-account').fill(ACCOUNTS.admin.account)
    await page.getByTestId('login-password').fill(ACCOUNTS.admin.password)
    await page.getByTestId('login-submit').click()
    await expect(page.getByTestId('user-menu-trigger')).toBeVisible()

    await page.getByTestId('user-menu-trigger').click()
    await page.getByTestId('logout').click()

    await expect(page.getByTestId('login-account')).toBeVisible()
    await expect(page).toHaveURL(/\/sh\/SH-01/)
    // 退出后 dev 自动登录必须被关掉，否则会被静默登回去
    const demo = await page.evaluate(() => ({
      token: sessionStorage.getItem('cfg.auth.token'),
      demoAccount: localStorage.getItem('cfg.demo.account'),
    }))
    expect(demo.token).toBeNull()
    expect(demo.demoAccount).toBe('')
  })
})
