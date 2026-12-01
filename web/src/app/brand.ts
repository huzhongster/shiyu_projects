/**
 * 产品品牌名的唯一出处。
 *
 * 组件 / 服务 / 路由标题都从这里取，改品牌只改这一个文件。
 * 例外：`web/index.html` 的 `<title>` 与 `<meta description>` 是静态模板，
 * 不参与打包、无法 import，需要手工同步。
 */
export const PRODUCT_NAME = '草莓工业AI小工单'

/** 完整产品描述，用于 `<meta>` 与文档标题。 */
export const PRODUCT_TAGLINE = `${PRODUCT_NAME}生产协同系统`

/** 全局 AI 智能助手（右下角悬浮入口 + 对话框）的品牌名。 */
export const AI_ASSISTANT_NAME = '草莓AI 工厂智能小助手'

/** 助手名过长时的短称，给空间受限的位置（如移动端、徽标）用。 */
export const AI_ASSISTANT_SHORT = '草莓AI 助手'
