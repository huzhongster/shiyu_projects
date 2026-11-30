/**
 * 未使用指引（首页未提问时展示的介绍卡片）。
 *
 * 数据来自 `public/data/intro-cards.json` —— **静态资源**，不走后端。
 * 原先用 axios 实例 `service` 请求 `/data/intro-cards.json`，一旦
 * `VITE_SERVER_BASEURL` 指向后端域名，这个请求就会打到后端 404。
 * 这里改用 `fetch` + `import.meta.env.BASE_URL`，与 `i18n.ts` 加载
 * `data/languages.json` 的方式保持一致。
 */

/** 介绍卡片。 */
export interface IntroCard {
  id: string
  titleKey: string
  descKey: string
  icon?: string
  path?: string
  query?: string
}

/** `intro-cards.json` 的内容结构。 */
export interface IntroContent {
  titleKey: string
  descKey: string
  cards: IntroCard[]
}

const INTRO_JSON = 'data/intro-cards.json'

/** 读取介绍卡片内容（失败时抛错，由调用方决定兜底）。 */
export const getIntroContent = async (): Promise<IntroContent> => {
  const url = `${import.meta.env.BASE_URL || '/'}${INTRO_JSON}`
  const response = await fetch(url, { cache: 'no-cache' })
  if (!response.ok) throw new Error(`加载 ${INTRO_JSON} 失败：HTTP ${response.status}`)
  const body = await response.json()
  return (body?.data ?? body) as IntroContent
}

export default getIntroContent
