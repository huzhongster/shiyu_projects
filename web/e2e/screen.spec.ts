/**
 * 数据大屏播放（SCR-01）：发布 → 用播放令牌渲染 → 令牌失效。
 *
 * 看板本身用接口创建，前端只负责「拿 `?token=` 去解析已发布快照并按组件取数」，
 * 所以这里不点设计器，直接用令牌验证播放链路——这正是投屏现场唯一会用的入口。
 */
import type { APIRequestContext } from '@playwright/test'

import { API_ORIGIN, expect, gotoApp, loginApi, loginAs, test } from './fixtures'

interface BoardRef {
  id: number
  name: string
  token: string
}

/** 建一块空画布的看板并发布，返回播放令牌。 */
async function publishBoard(request: APIRequestContext, stamp: number): Promise<BoardRef> {
  const { accessToken } = await loginApi(request, 'admin')
  const headers = { Authorization: `Bearer ${accessToken}` }

  const created = await request.post(`${API_ORIGIN}/api/v1/dashboards`, {
    headers,
    data: { code: `E2E-SCR-${stamp}`, name: `E2E 车间看板 ${stamp}` },
  })
  const createdBody = await created.json()
  expect(created.ok(), `建看板失败 ${created.status()}: ${JSON.stringify(createdBody)}`).toBeTruthy()
  const id = Number(createdBody.data.id)

  const published = await request.post(`${API_ORIGIN}/api/v1/dashboards/${id}/publish`, { headers })
  const publishedBody = await published.json()
  expect(published.ok(), `发布失败 ${published.status()}: ${JSON.stringify(publishedBody)}`).toBeTruthy()
  expect(publishedBody.data.token, '发布未返回播放令牌').toBeTruthy()

  return { id, name: `E2E 车间看板 ${stamp}`, token: String(publishedBody.data.token) }
}

/** 下线看板（顺带吊销播放令牌），避免用例之间互相看到对方的看板。 */
async function dropBoard(request: APIRequestContext, id: number): Promise<void> {
  const { accessToken } = await loginApi(request, 'admin')
  const headers = { Authorization: `Bearer ${accessToken}` }
  await request.post(`${API_ORIGIN}/api/v1/dashboards/${id}/offline`, { headers })
  await request.delete(`${API_ORIGIN}/api/v1/dashboards/${id}`, { headers })
}

test.describe('数据大屏 SCR-01', () => {
  test('有效令牌能渲染出看板名称', async ({ page, request, problems }) => {
    const stamp = Date.now()
    const board = await publishBoard(request, stamp)
    try {
      await loginAs(page, request, 'admin')
      await gotoApp(page, `/screen/SCR-01?token=${encodeURIComponent(board.token)}`)

      await expect(page.getByTestId('scr-root')).toBeVisible()
      await expect(page.getByTestId('scr-invalid')).toHaveCount(0)
      await expect(page.getByTestId('scr-name')).toHaveText(board.name)
      expect(problems, `页面报错：\n${problems.join('\n')}`).toEqual([])
    } finally {
      await dropBoard(request, board.id)
    }
  })

  test('伪造令牌显示「链接无效」而不是空白页', async ({ page, request }) => {
    await loginAs(page, request, 'admin')
    await gotoApp(page, '/screen/SCR-01?token=not-a-real-token')

    await expect(page.getByTestId('scr-invalid')).toBeVisible()
    await expect(page.getByText('播放链接无效或已失效')).toBeVisible()
  })

  test('看板下线后旧令牌立即失效', async ({ page, request }) => {
    const stamp = Date.now()
    const board = await publishBoard(request, stamp)
    try {
      await loginAs(page, request, 'admin')
      await gotoApp(page, `/screen/SCR-01?token=${encodeURIComponent(board.token)}`)
      await expect(page.getByTestId('scr-name')).toHaveText(board.name)

      await dropBoard(request, board.id)

      await gotoApp(page, `/screen/SCR-01?token=${encodeURIComponent(board.token)}`)
      await expect(page.getByTestId('scr-invalid')).toBeVisible()
    } finally {
      // 已删过，重复调用会被后端忽略（404/幂等），这里只兜底清理残留
      await dropBoard(request, board.id)
    }
  })
})
