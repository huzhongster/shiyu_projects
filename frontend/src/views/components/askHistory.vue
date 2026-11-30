<script setup lang="ts">
import { nextTick, onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Delete, Refresh, Search } from '@element-plus/icons-vue'
import { useRouter } from 'vue-router'
import { batchDeleteConversations, deleteConversation, getConversationDetail, getConversationList } from '@/api/ai'
import ScrollPageList from '@/components/ScrollPageList.vue'
import type { AskHistoryListItem, ChatMessage, HistoryData } from '@/views/ask/ai'
import { bus } from '@/utils/bus'

const keyword = ref('')
const listRef = ref<InstanceType<typeof ScrollPageList>>()
const deletingIds = ref<string[]>([])
const detailLoadingIds = ref<string[]>([])
const selectedIds = ref<string[]>([])
const batchDeleting = ref(false)
const { t } = useI18n()

let searchTimer: number | undefined

const router = useRouter()
// 获取列表项对应的会话 ID
const getConversationId = (item: any) => String(item?.conversation_id || '')

// 获取列表项展示标题
const getHistoryTitle = (item: any) => (
  item?.first_user_query || t('history.unnamed')
)

// 判断指定列表项是否正在删除
const isDeleting = (item: any) => deletingIds.value.includes(getConversationId(item))

// 判断指定列表项是否正在加载详情
const isDetailLoading = (item: any) => detailLoadingIds.value.includes(getConversationId(item))

// 判断指定列表项是否已被选中用于批量删除
const isSelected = (item: any) => selectedIds.value.includes(getConversationId(item))

// 勾选或取消勾选某条历史记录，和行点击打开详情互不影响
const toggleSelected = (item: any, checked: string | number | boolean) => {
  const id = getConversationId(item)
  if (!id) return

  if (Boolean(checked)) {
    if (!selectedIds.value.includes(id)) {
      selectedIds.value = [...selectedIds.value, id]
    }
    return
  }

  selectedIds.value = selectedIds.value.filter((selectedId) => selectedId !== id)
}

// 加载历史对话分页列表
const loadHistory = async (params: { page: number; page_size: number }) => {
  try {
    return await getConversationList({
      ...params,
      keyword: keyword.value.trim(),
    })
  } catch (error) {
    console.error('Failed to load conversation history:', error)
    ElMessage.error(error.msg || t('error.load_failed'))
    throw error
  }
}

// 按当前关键字重新加载列表
const reloadHistory = () => {
  if (searchTimer) window.clearTimeout(searchTimer)
  selectedIds.value = []
  listRef.value?.reload()
}

// 处理关键字输入，防抖后重新查询第一页
const handleKeywordInput = () => {
  if (searchTimer) window.clearTimeout(searchTimer)
  searchTimer = window.setTimeout(reloadHistory, 2000)
}

const openAskHistory = async (history: HistoryData) => {
  await router.push('/ask/index')
  await nextTick()
  bus.emit('restore-ask', history)
}

const handleAskFinally = (data: AskHistoryListItem) => {
  listRef.value?.prependItem(data)
}

// 后端 `/conversations/{id}` 的 page_size 上限是 500（超过直接 422），
// 因此按 500 一页循环取完，既不会触发参数校验失败，也不会截断长会话。
const DETAIL_PAGE_SIZE = 500
const DETAIL_MAX_PAGES = 40

// 逐页拉取指定会话的全部消息
const loadAllMessages = async (threadId: string): Promise<any[]> => {
  const rows: any[] = []
  for (let page = 1; page <= DETAIL_MAX_PAGES; page += 1) {
    const res = await getConversationDetail(threadId, {
      page,
      page_size: DETAIL_PAGE_SIZE,
    })
    const chunk = Array.isArray(res?.data) ? res.data : []
    rows.push(...chunk)
    const totalPages = Number(res?.total_pages || 1)
    if (!chunk.length || page >= totalPages) break
  }
  return rows
}

// 点击历史记录后加载详情，并通知父组件打开问答页回显
const selectHistory = async (item: any) => {
  const id = getConversationId(item)
  if (!id || isDetailLoading(item)) return

  detailLoadingIds.value = [...detailLoadingIds.value, id]
  try {
    const rawItems = await loadAllMessages(id)
    // 丢掉没有 role 的脏行，避免把空数组塞进消息列表里
    const items: ChatMessage[] = rawItems
      .filter((row: any) => Boolean(row?.role))
      .map((row: any) => {
        const obj: ChatMessage = {
          role: row.role,
          content: row.content || '',
        }
        if (row.role === 'user') {
          obj.otherQue = {
            // 后端 `db_archive.get_messages` 已把 attachments / artifacts 从
            // metadata_json 提到行顶层，优先读顶层；老数据只有 metadata_json。
            attachments: row?.attachments || row?.metadata_json?.attachments || []
          }
        } else {
          obj.otherContent = {
            artifacts: row?.artifacts || row?.metadata_json?.artifacts || [],
          }
        }
        return obj
      })
    await openAskHistory({conversation_id: id, items,})
  } catch (error) {
    ElMessage.error(error.msg || t('error.load_failed'))
  } finally {
    detailLoadingIds.value = detailLoadingIds.value.filter((itemId) => itemId !== id)
  }
}

// 删除指定历史记录，并从当前分页列表中移除
const handleDelete = async (item: any) => {
  const id = getConversationId(item)
  if (!id || deletingIds.value.includes(id)) return

  deletingIds.value = [...deletingIds.value, id]
  try {
    await deleteConversation(id)
    listRef.value?.removeItem((history: any) => getConversationId(history) === id)
    selectedIds.value = selectedIds.value.filter((selectedId) => selectedId !== id)
    ElMessage.success(t('common.delete_success'))
  } catch (error) {
    ElMessage.error(error.msg || t('common.delete_failed'))
  } finally {
    deletingIds.value = deletingIds.value.filter((itemId) => itemId !== id)
  }
}

// 批量删除已勾选的历史记录，接口会自动过滤空值和重复 ID。
const batchDelete = async () => {
  const threadIds = selectedIds.value.filter(Boolean)
  if (!threadIds.length || batchDeleting.value) return

  try {
    await ElMessageBox.confirm(
      t('history.batch_delete_confirm', { count: threadIds.length }),
      t('common.batch_delete'),
      {
        type: 'warning',
        confirmButtonText: t('common.confirm'),
        cancelButtonText: t('common.cancel'),
        closeOnClickModal: false,
        center: true,
      },
    )
  } catch {
    return
  }

  batchDeleting.value = true
  try {
    const res = await batchDeleteConversations(threadIds)
    const deletedIds = Array.isArray(res?.deleted_ids) ? res.deleted_ids.map(String) : threadIds
    const deletedIdSet = new Set(deletedIds)

    listRef.value?.removeItem((history: any) => deletedIdSet.has(getConversationId(history)))
    selectedIds.value = selectedIds.value.filter((id) => !deletedIdSet.has(id))
    ElMessage.success(t('common.delete_success'))
  } catch (error) {
    ElMessage.error(error.msg || t('common.delete_failed'))
  } finally {
    batchDeleting.value = false
  }
}

bus.on('finally-ask', handleAskFinally)

onUnmounted(() => {
  if (searchTimer) window.clearTimeout(searchTimer)
  bus.off('finally-ask', handleAskFinally)
})
</script>

<template>
  <div class="history-container">
    <div class="history-header">
      <div class="history-title">{{ t('history.title') }}</div>
      <div class="history-btns">
        <el-input
            v-model="keyword"
            class="history-search"
            size="small"
            :placeholder="t('common.placeholder_input')"
            clearable
            :prefix-icon="Search"
            @clear="handleKeywordInput"
            @input="handleKeywordInput"
        />
        <el-button class="history-btn" text :icon="Refresh" :title="t('common.refresh')" @click="reloadHistory"></el-button>
        <el-tooltip :content="t('common.batch_delete')" placement="top">
          <el-button
            class="history-btn"
            text
            :icon="Delete"
            :disabled="!selectedIds.length"
            :loading="batchDeleting"
            @click="batchDelete"
          ></el-button>
        </el-tooltip>
      </div>
    </div>

    <ScrollPageList
      ref="listRef"
      class="history-list"
      :load="loadHistory"
      :empty-text="t('history.empty')"
      :loading-text="t('common.loading')"
      :finished-text="t('common.no_more')"
      :pageSize="50"
    >
      <template #default="{ list }">
        <div
          v-for="item in list"
          :key="getConversationId(item)"
          class="history-row"
          :class="{ loading: isDetailLoading(item) }"
          role="button"
          tabindex="0"
          @click="selectHistory(item)"
          @keydown.enter="selectHistory(item)"
        >
          <el-checkbox
            class="history-checkbox"
            :model-value="isSelected(item)"
            :disabled="isDeleting(item) || isDetailLoading(item)"
            @click.stop
            @keydown.enter.stop
            @keydown.space.stop
            @change="(checked: any) => toggleSelected(item, checked)"
          />
          <div class="history-item" :title="getHistoryTitle(item)">
            <span class="history-name">{{ getHistoryTitle(item) }}</span>
          </div>

          <el-popconfirm
            placement="right-start"
            :title="t('common.confirm_delete_record')"
            :confirm-button-text="t('common.confirm')"
            :cancel-button-text="t('common.cancel')"
            @confirm="handleDelete(item)"
          >
            <template #reference>
              <el-icon
                class="history-btn"
                @click.stop
                @keydown.enter.stop
                @keydown.space.stop
              >
                <Delete />
              </el-icon>
            </template>
          </el-popconfirm>
        </div>
      </template>
    </ScrollPageList>
  </div>
</template>

<style scoped lang="scss">
.history-container {
  min-height: 0;
  display: flex;
  flex: 1;
  flex-direction: column;
}

.history-header {
  padding: var(--spac-xs) 0 var(--spac-xs) var(--spac-xs);
  .history-btns {
    display: flex;
    align-items: center;
    gap: var(--spac-xs);
    margin-top: var(--spac-xs);
  }
}

.history-title {
  min-width: 0;
  flex: 1;
  color: var(--text-grey);
  font-size: var(--text-xs);
  line-height: 1.4;
  white-space: nowrap;
}

.history-search {
  flex: 1;
}

.history-btn {
  width: 2rem;
  height: 2rem;
  margin: 0;
  color: var(--text-grey);
  &:hover {
    color: var(--red-color);
  }
}

.history-list {
  flex: 1;
  min-height: 0;
  margin-right: calc(var(--spac-sm) * -1);
  padding-right: var(--spac-sm);
}

.history-row {
  min-width: 0;
  height: 2rem;
  border: 0;
  border-radius: var(--rounded-xs);
  padding: 0;
  display: flex;
  align-items: center;
  gap: var(--spac-2xs);
  color: inherit;
  background: transparent;
  text-align: left;
  cursor: pointer;
  transition: background 0.2s ease;

  &:hover {
    background: var(--primary-light);

    .history-item {
      color: var(--primary-color);
    }
  }

  &.loading {
    cursor: wait;
    opacity: 0.72;
  }
}

.history-checkbox {
  width: 2rem;
  height: 2rem;
  display: flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;

  :deep(.el-checkbox__label) {
    display: none;
  }
}

.history-item {
  min-width: 0;
  flex: 1;
  color: var(--text-secondary);
  font-size: var(--text-sm);
  line-height: 1;
  overflow: hidden;
  transition: color 0.2s ease;
}

.history-name {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
