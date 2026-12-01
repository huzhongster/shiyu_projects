/**
 * 车间终端：KIO-01 报工工作台（工位机/大屏）与 KIO-03 PDA。
 *
 * 这两页是「无页头的终端壳」，用的是 `TerminalLayout`，最容易在改造导航时被漏测。
 */
import { expect, gotoApp, loginAs, test } from './fixtures'

test.describe('车间终端', () => {
  test('报工工作台渲染指标卡与在制任务', async ({ page, request, problems }) => {
    await loginAs(page, request, 'admin')
    await gotoApp(page, '/terminal/KIO-01')

    await expect(page.getByTestId('kio-board')).toBeVisible()
    // 看板数据来自 /kiosk/metrics + /tasks，取数失败会被 pageerror / 5xx 捕获
    expect(problems, `页面报错：\n${problems.join('\n')}`).toEqual([])
  })

  test('PDA 扫码页渲染扫码输入框', async ({ page, request, problems }) => {
    await loginAs(page, request, 'admin')
    await gotoApp(page, '/terminal/KIO-03')

    await expect(page.getByTestId('kio-pda')).toBeVisible()
    expect(problems, `页面报错：\n${problems.join('\n')}`).toEqual([])
  })
})
