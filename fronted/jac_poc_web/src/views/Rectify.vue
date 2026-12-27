<template>
  <div class="rectify-page">
    <!-- 顶部 KPI -->
    <div class="rectify-kpis">
      <div class="panel kpi-card">
        <div class="kpi-label">整改工单总数</div>
        <div class="kpi-value">{{ stats?.total ?? '—' }}</div>
        <div class="kpi-sub">MES 历史 + 平台工单</div>
      </div>
      <div class="panel kpi-card kpi-warn">
        <div class="kpi-label">进行中 / 待处理</div>
        <div class="kpi-value">{{ stats?.open ?? '—' }}</div>
        <div class="kpi-sub">待处理 {{ stats?.byStatus?.['待处理'] ?? 0 }} · 进行中 {{ stats?.byStatus?.['进行中'] ?? 0 }}</div>
      </div>
      <div class="panel kpi-card kpi-ok">
        <div class="kpi-label">已闭环</div>
        <div class="kpi-value">{{ stats?.closed ?? '—' }}</div>
        <div class="kpi-sub">闭环率 {{ stats?.closeRate ?? 0 }}%</div>
      </div>
      <div class="panel kpi-card" :class="{ 'kpi-alarm': (stats?.overdue || 0) > 0 }">
        <div class="kpi-label">超期</div>
        <div class="kpi-value">{{ stats?.overdue ?? '—' }}</div>
        <div class="kpi-sub">平均周期 {{ stats?.avgCycleDays ?? '—' }} 天</div>
      </div>
      <div class="panel kpi-card" :class="stats?.passed ? 'kpi-ok' : 'kpi-warn'">
        <div class="kpi-label">AC-11 达标</div>
        <div class="kpi-value">{{ stats ? (stats.passed ? '达标' : '未达标') : '—' }}</div>
        <div class="kpi-sub">目标 ≥ {{ stats?.target ?? 95 }}%</div>
      </div>
      <div class="panel kpi-card">
        <div class="kpi-label">知识回流率</div>
        <div class="kpi-value">{{ stats?.kbRate ?? '—' }}%</div>
        <div class="kpi-sub">已回流 {{ stats?.kb ?? 0 }} 单 / 已闭环口径</div>
      </div>
    </div>

    <div v-if="stats?.truncated" class="rectify-warn">
      当前工单数量达到单次合并读取上限，统计仅基于已读取数据；请缩小筛选范围。
    </div>

    <!-- 主表格 -->
    <div class="panel">
      <div class="panel-title panel-title--bar rectify-title">
        <span>协同整改闭环工单（发现问题 → 定位原因 → 协同整改 → 效果验证 → 回流知识库）</span>
        <div class="rectify-title-actions">
          <button class="btn btn-sm" type="button" :disabled="loading || statsLoading" @click="refreshAll">
            {{ loading || statsLoading ? '刷新中…' : '刷新' }}
          </button>
          <button v-if="canWrite" class="btn btn-sm btn-primary" type="button" @click="openCreate">新建整改</button>
        </div>
      </div>

      <div class="rectify-status-tabs" role="tablist" aria-label="工单状态">
        <button
          v-for="tab in statusTabs"
          :key="tab.key"
          type="button"
          role="tab"
          class="rectify-status-tab"
          :class="[`rectify-status-tab--${tab.tone}`, { active: statusFilter === tab.key }]"
          :aria-selected="statusFilter === tab.key"
          @click="setStatus(tab.key)"
        >
          <span class="rectify-status-count">{{ tab.count }}</span>
          <span class="rectify-status-label">{{ tab.label }}</span>
        </button>
      </div>

      <FilterBar @submit="applyFilters">
        <label class="filter-field">
          <span>关键词</span>
          <input
            v-model.trim="filters.keyword"
            class="search-input"
            placeholder="工单号 / 问题 / 措施 / 责任部门 / 供应商"
            @keyup.enter="applyFilters"
          />
        </label>
        <label class="filter-field">
          <span>来源</span>
          <select v-model="filters.source" class="search-input">
            <option value="">全部</option>
            <option v-for="s in SOURCES" :key="s" :value="s">{{ s }}</option>
          </select>
        </label>
        <label class="filter-field">
          <span>责任部门</span>
          <input v-model.trim="filters.dept" class="search-input" style="width:110px" placeholder="如 质量部" />
        </label>
        <label class="filter-field">
          <span>数据来源</span>
          <select v-model="filters.dataSource" class="search-input">
            <option value="">全部</option>
            <option value="mes">MES 历史</option>
            <option value="platform">平台工单</option>
            <option value="overlay">MES 已平台更新</option>
          </select>
        </label>
        <label class="filter-field">
          <span>责任类型</span>
          <select v-model="filters.ownerType" class="search-input">
            <option value="">全部</option>
            <option value="内部">内部</option>
            <option value="供应商">供应商</option>
          </select>
        </label>
        <label class="filter-field">
          <span>8D 阶段</span>
          <select v-model="filters.d8Stage" class="search-input">
            <option value="">全部</option>
            <option v-for="s in D8_STAGES" :key="s" :value="s">{{ s }}</option>
          </select>
        </label>
        <label class="filter-field">
          <span>创建起</span>
          <input v-model="filters.start" type="date" class="search-input" />
        </label>
        <label class="filter-field">
          <span>创建止</span>
          <input v-model="filters.end" type="date" class="search-input" />
        </label>
        <template #actions>
          <span class="muted">命中 {{ total }} 张工单</span>
          <button class="btn btn-sm btn-primary" type="submit" :disabled="loading">查询</button>
          <button class="btn btn-sm" type="button" :disabled="loading" @click="resetFilters">重置</button>
        </template>
      </FilterBar>

      <p v-if="!canWrite" class="rectify-readonly-tip">
        当前账号仅有查看权限；新建、分派、反馈、验证、闭环等写操作需要整改写权限（quality / process / engineer 或系统管理员的整改管理权限）。
      </p>
      <p v-if="flash" class="rectify-flash" role="status">{{ flash }}</p>

      <PageState
        :loading="loading"
        :error="err"
        :empty="!loading && !err && rows.length === 0"
        loading-text="整改工单加载中…"
        description="暂无符合条件的整改工单"
        @retry="refreshAll"
      >
        <div class="rectify-table-wrap">
          <table class="tbl rectify-table">
            <thead>
              <tr>
                <th>工单号</th>
                <th>来源 / 数据源</th>
                <th>问题描述</th>
                <th>责任部门 / 人</th>
                <th>计划 / 实际完成</th>
                <th>状态</th>
                <th>验证 / 知识回流</th>
                <th>存证</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="r in rows"
                :key="r.rw"
                :class="{ 'row-alarm': r.overdue, 'row-warn': !r.closed && !r.overdue }"
                class="rectify-row"
                @click="openDetail(r.rw)"
              >
                <td class="rectify-rw">{{ r.rw }}</td>
                <td>
                  <div>{{ r.source || '—' }}</div>
                  <span class="tag" :class="dataSourceTag(r.dataSource)">{{ dataSourceLabel(r.dataSource) }}</span>
                </td>
                <td class="rectify-problem" :title="r.problem">{{ r.problem || '—' }}</td>
                <td>
                  <div>{{ r.dept || '—' }}</div>
                  <div class="muted">{{ r.person || '未分派' }}</div>
                </td>
                <td class="rectify-date">
                  <div>{{ r.plan || '—' }}</div>
                  <div class="muted">{{ r.actual || '—' }}</div>
                </td>
                <td>
                  <span class="tag" :class="statusTag(r)">{{ r.status }}</span>
                  <div v-if="r.overdue" class="rectify-overdue">已超期</div>
                  <div v-if="r.d8Stage" class="muted">8D {{ r.d8Stage }}<span v-if="r.d8Due"> · {{ r.d8Due }}</span></div>
                </td>
                <td>
                  <div v-if="r.verify" class="rectify-verify" :title="r.verify">{{ r.verify }}</div>
                  <div class="rectify-tags">
                    <span class="tag" :class="r.kb === '是' ? 'tag-blue' : 'tag-gray'">知识回流 {{ r.kb }}</span>
                    <span v-if="r.verifyPassed === true" class="tag tag-green">验证通过</span>
                    <span v-else-if="r.verifyPassed === false" class="tag tag-red">验证未通过</span>
                  </div>
                </td>
                <td>
                  <span v-if="r.evidence?.status" class="tag" :class="evidenceTag(r.evidence.status)">{{ r.evidence.status }}</span>
                  <span v-else class="muted">—</span>
                </td>
                <td class="rectify-ops" @click.stop>
                  <button class="btn btn-sm" type="button" @click="openDetail(r.rw)">查看</button>
                  <template v-if="canWrite && !r.closed">
                    <button class="btn btn-sm" type="button" @click="openAction('edit', r)">分派</button>
                    <button class="btn btn-sm" type="button" @click="openAction('feedback', r)">反馈</button>
                    <button class="btn btn-sm" type="button" @click="openAction('verify', r)">验证</button>
                    <button class="btn btn-sm btn-primary" type="button" @click="openAction('close', r)">闭环</button>
                  </template>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <AppPager
          :page="page"
          :pages="pages"
          :total="total"
          :total-label="`共 ${total} 条`"
          aria-label="整改工单分页"
          @change="changePage"
        />
      </PageState>
    </div>

    <!-- 详情弹窗 -->
    <AppModal :open="detailOpen" :title="detail ? `工单详情 · ${detail.rw}` : '工单详情'" body-class="rectify-modal-body" @close="closeDetail">
      <div v-if="detailLoading" class="muted">工单详情加载中…</div>
      <div v-else-if="detailErr" class="rectify-error">
        <p>{{ detailErr }}</p>
        <button class="btn btn-sm" type="button" @click="detail?.rw && openDetail(detail.rw)">重试</button>
      </div>
      <div v-else-if="detail" class="rectify-detail">
        <div class="rectify-detail-head">
          <div class="rectify-detail-rw">{{ detail.rw }}</div>
          <div class="rectify-detail-badges">
            <span class="tag" :class="statusTag(detail)">{{ detail.status }}</span>
            <span v-if="detail.overdue" class="tag tag-red">已超期</span>
            <span class="tag" :class="dataSourceTag(detail.dataSource)">{{ dataSourceLabel(detail.dataSource) }}</span>
            <span v-if="detail.verifyPassed === true" class="tag tag-green">验证通过</span>
            <span v-else-if="detail.verifyPassed === false" class="tag tag-red">验证未通过</span>
          </div>
          <div class="rectify-detail-actions">
            <template v-if="canWrite && !detail.closed">
              <button class="btn btn-sm" type="button" @click="openAction('edit', detail)">分派 / 编辑</button>
              <button class="btn btn-sm" type="button" @click="openAction('feedback', detail)">提交反馈</button>
              <button class="btn btn-sm" type="button" @click="openAction('verify', detail)">效果验证</button>
              <button class="btn btn-sm btn-primary" type="button" @click="openAction('close', detail)">关闭并回流</button>
            </template>
            <span v-else-if="detail.closed" class="tag tag-green">已闭环（终态）</span>
          </div>
        </div>

        <div class="rectify-info-grid">
          <div class="rectify-field rectify-field--wide">
            <span>问题描述</span>
            <p>{{ detail.problem || '—' }}</p>
          </div>
          <div class="rectify-field"><span>来源</span><b>{{ detail.source || '—' }}</b></div>
          <div class="rectify-field"><span>责任部门</span><b>{{ detail.dept || '—' }}</b></div>
          <div class="rectify-field"><span>责任人</span><b>{{ detail.person || '未分派' }}</b></div>
          <div class="rectify-field"><span>创建时间</span><b>{{ detail.create || '—' }}</b></div>
          <div class="rectify-field"><span>计划完成</span><b>{{ detail.plan || '—' }}</b></div>
          <div class="rectify-field"><span>实际完成</span><b>{{ detail.actual || '—' }}</b></div>
          <div class="rectify-field"><span>供应商 / 责任类型</span><b>{{ detail.supplierCode || '—' }} · {{ detail.ownerType || '内部' }}</b></div>
          <div class="rectify-field"><span>8D 阶段 / 到期</span><b>{{ detail.d8Stage || '—' }}<template v-if="detail.d8Due"> · {{ detail.d8Due }}</template></b></div>
          <div class="rectify-field"><span>更新人 / 版本</span><b>{{ detail.updatedBy || '—' }} · v{{ detail.version || 1 }}</b></div>
          <div class="rectify-field"><span>关联来源</span>
            <b v-if="detail.linkType || detail.linkRef">
              <a class="rectify-link" href="javascript:void(0)" @click.prevent="goSource(detail)">{{ sourceLinkLabel(detail) }}</a>
            </b>
            <b v-else>—</b>
          </div>
          <div class="rectify-field"><span>知识回流</span>
            <b>
              {{ detail.kb === '是' ? '是' : '否' }}
              <a v-if="detail.kbDocId" class="rectify-link" href="javascript:void(0)" @click.prevent="goKnowledge">{{ detail.kbDocId }}</a>
            </b>
          </div>
          <div class="rectify-field"><span>存证状态</span>
            <b>
              <span v-if="detail.evidence?.status" class="tag" :class="evidenceTag(detail.evidence.status)">{{ detail.evidence.status }}</span>
              <span v-else>未登记</span>
              <span v-if="detail.evidence?.mode" class="muted"> · {{ detail.evidence.mode }}</span>
              <a class="rectify-link" href="javascript:void(0)" @click.prevent="goEvidence">查看存证台账</a>
            </b>
          </div>
          <div class="rectify-field rectify-field--wide">
            <span>整改措施</span>
            <p>{{ detail.measure || '—' }}</p>
          </div>
          <div class="rectify-field rectify-field--wide">
            <span>验证结论</span>
            <p>{{ detail.verify || '—' }}</p>
          </div>
        </div>

        <div class="detail-section" style="margin-top:18px">
          <h4><span class="sec-icon">◷</span>操作时间线</h4>
          <div v-if="!detail.events || detail.events.length === 0" class="muted">
            {{ detail.dataSource === 'mes' ? 'MES 历史工单暂无平台操作记录；首次编辑/反馈/闭环后将生成平台留痕。' : '暂无操作记录' }}
          </div>
          <ol v-else class="rectify-timeline">
            <li v-for="(e, idx) in detail.events" :key="idx" class="rectify-event" :class="`rectify-event--${e.action}`">
              <div class="rectify-event-head">
                <span class="rectify-event-action">{{ eventLabel(e.action) }}</span>
                <span class="muted">{{ e.at || '—' }}</span>
                <span class="muted">操作人：{{ e.actor || '系统' }}</span>
              </div>
              <div v-if="e.note" class="rectify-event-note">{{ e.note }}</div>
              <div v-if="eventPayloadText(e)" class="rectify-event-payload">{{ eventPayloadText(e) }}</div>
            </li>
          </ol>
        </div>
      </div>
    </AppModal>

    <!-- 新建/编辑/反馈/验证/关闭弹窗 -->
    <AppModal :open="!!modalMode" :title="modalTitle" @close="closeModal">
      <form class="rectify-form" @submit.prevent="submitModal">
        <template v-if="modalMode === 'create'">
          <p class="rectify-form-tip">新建平台整改工单将写入归档库，并自动记录审计、存证与时间线。</p>
          <label>来源
            <select v-model="form.source" class="search-input">
              <option v-for="s in SOURCES" :key="s" :value="s">{{ s }}</option>
            </select>
          </label>
          <label class="rectify-form-wide">问题描述 *
            <textarea v-model.trim="form.problem_desc" class="search-input" rows="3" maxlength="1024" required placeholder="描述问题现象、涉及点位/设备/批次/车辆等" />
          </label>
          <label>责任部门
            <input v-model.trim="form.resp_dept" class="search-input" maxlength="64" placeholder="如 质量部" />
          </label>
          <label>责任人
            <input v-model.trim="form.resp_person" class="search-input" maxlength="64" placeholder="可留空，后续分派" />
          </label>
          <label>计划完成
            <input v-model="form.plan_finish" type="date" class="search-input" />
          </label>
          <label>关联类型
            <select v-model="form.link_type" class="search-input">
              <option value="">无</option>
              <option value="alarm">告警</option>
              <option value="supplier_alert">供应商预警</option>
              <option value="spc">SPC 判异</option>
              <option value="equipment">设备</option>
              <option value="trace">追溯</option>
              <option value="inspection">巡检</option>
            </select>
          </label>
          <label>关联对象 ID
            <input v-model.trim="form.link_ref" class="search-input" maxlength="64" placeholder="如告警 ID / 预警 ID" />
          </label>
          <label>责任类型
            <select v-model="form.owner_type" class="search-input">
              <option value="内部">内部</option>
              <option value="供应商">供应商</option>
            </select>
          </label>
          <label>供应商编码
            <input v-model.trim="form.supplier_code" class="search-input" maxlength="32" placeholder="供应商责任时填写" />
          </label>
          <label>8D 阶段
            <select v-model="form.d8_stage" class="search-input">
              <option value="">无</option>
              <option v-for="s in D8_STAGES" :key="s" :value="s">{{ s }}</option>
            </select>
          </label>
          <label>8D 到期
            <input v-model="form.d8_due" type="date" class="search-input" />
          </label>
          <label class="rectify-form-wide">初始整改措施
            <textarea v-model.trim="form.measure" class="search-input" rows="2" maxlength="1024" />
          </label>
        </template>

        <template v-else>
          <div class="rectify-form-ticket">工单：<b>{{ form.rw }}</b> · {{ form.problem }}</div>
          <template v-if="modalMode === 'edit'">
            <label>责任部门
              <input v-model.trim="form.resp_dept" class="search-input" maxlength="64" />
            </label>
            <label>责任人
              <input v-model.trim="form.resp_person" class="search-input" maxlength="64" />
            </label>
            <label>计划完成
              <input v-model="form.plan_finish" type="date" class="search-input" />
            </label>
            <label>责任类型
              <select v-model="form.owner_type" class="search-input">
                <option value="内部">内部</option>
                <option value="供应商">供应商</option>
              </select>
            </label>
            <label>供应商编码
              <input v-model.trim="form.supplier_code" class="search-input" maxlength="32" />
            </label>
            <label>8D 阶段
              <select v-model="form.d8_stage" class="search-input">
                <option value="">无</option>
                <option v-for="s in D8_STAGES" :key="s" :value="s">{{ s }}</option>
              </select>
            </label>
            <label>8D 到期
              <input v-model="form.d8_due" type="date" class="search-input" />
            </label>
            <label class="rectify-form-wide">整改措施
              <textarea v-model.trim="form.measure" class="search-input" rows="3" maxlength="1024" />
            </label>
            <label class="rectify-form-wide">操作说明
              <textarea v-model.trim="form.note" class="search-input" rows="2" maxlength="1000" placeholder="写入时间线（可留空）" />
            </label>
          </template>

          <template v-else-if="modalMode === 'feedback'">
            <label class="rectify-form-wide">整改措施 *
              <textarea v-model.trim="form.measure" class="search-input" rows="4" maxlength="1024" required placeholder="填写实际整改措施与完成情况" />
            </label>
            <label>实际完成日期
              <input v-model="form.actual_finish" type="date" class="search-input" />
            </label>
            <label class="rectify-form-wide">备注
              <textarea v-model.trim="form.note" class="search-input" rows="2" maxlength="1000" />
            </label>
          </template>

          <template v-else-if="modalMode === 'verify'">
            <label>验证结论
              <select v-model="form.result" class="search-input">
                <option value="通过">通过</option>
                <option value="不通过">不通过</option>
              </select>
            </label>
            <label>验证指标
              <input v-model.trim="form.metric" class="search-input" maxlength="64" placeholder="如 MQ-03.cpk / 膜厚" />
            </label>
            <label>整改前
              <input v-model="form.before" type="number" step="any" class="search-input" />
            </label>
            <label>整改后
              <input v-model="form.after" type="number" step="any" class="search-input" />
            </label>
            <label class="rectify-form-wide">验证说明
              <textarea v-model.trim="form.verify_result" class="search-input" rows="2" maxlength="512" placeholder="可留空，后端按指标自动生成" />
            </label>
            <p class="rectify-form-tip">提示：若填写整改前后数值且整改后变差，即使选择“通过”，服务端也会判定为未通过。</p>
          </template>

          <template v-else-if="modalMode === 'close'">
            <label>实际完成日期
              <input v-model="form.actual_finish" type="date" class="search-input" />
            </label>
            <label>是否回流知识库
              <select v-model="form.feedback_kb" class="search-input">
                <option value="是">是（生成整改案例知识文档）</option>
                <option value="否">否</option>
              </select>
            </label>
            <label class="rectify-form-wide">验证 / 关闭结论
              <textarea v-model.trim="form.verify_result" class="search-input" rows="3" maxlength="512" placeholder="可留空，沿用已有验证结论" />
            </label>
            <p class="rectify-form-tip">关闭后工单进入终态，不能回退；选择“回流知识库”时会真实生成知识库文档与分片。</p>
          </template>
        </template>

        <p v-if="modalErr" class="rectify-error">{{ modalErr }}</p>
        <div class="rectify-form-actions">
          <button class="btn btn-sm" type="button" :disabled="busy" @click="closeModal">取消</button>
          <button class="btn btn-sm btn-primary" type="submit" :disabled="busy">
            {{ busy ? '提交中…' : modalSubmitText }}
          </button>
        </div>
      </form>
    </AppModal>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import {
  closeRectify, createRectify, feedbackRectify, getRectify, getRectifyDetail,
  getRectifyStats, pageMeta, updateRectify, verifyRectify,
} from '@/api';
import { hasPermission } from '@/store/auth';
import AppModal from '@/components/ui/AppModal.vue';
import AppPager from '@/components/ui/AppPager.vue';
import FilterBar from '@/components/ui/FilterBar.vue';
import PageState from '@/components/ui/PageState.vue';

const SOURCES = ['SPC判异', '缺陷', '预测维护', '供应商', 'IQC', '巡检', '设备', '整改超期'];
const D8_STAGES = ['D1', 'D2', 'D3', 'D4', 'D5', 'D6', 'D7', 'D8'];
const PAGE_SIZE = 20;

const route = useRoute();
const router = useRouter();
const canWrite = computed(() => hasPermission('business:write') || hasPermission('rectify:write'));

const rows = ref([]);
const stats = ref(null);
const total = ref(0);
const page = ref(1);
const pageSize = PAGE_SIZE;
const loading = ref(false);
const statsLoading = ref(false);
const err = ref('');
const flash = ref('');
let flashTimer = null;

const filters = reactive({
  keyword: '', source: '', dept: '', dataSource: '', ownerType: '',
  d8Stage: '', start: '', end: '',
});
const statusFilter = ref('all');

const detailOpen = ref(false);
const detail = ref(null);
const detailLoading = ref(false);
const detailErr = ref('');

const modalMode = ref('');
const form = reactive({});
const modalErr = ref('');
const busy = ref(false);

const pages = computed(() => Math.max(1, Math.ceil(total.value / pageSize)));
const statusTabs = computed(() => [
  { key: 'all', label: '全部', tone: 'all', count: stats.value?.total ?? total.value },
  { key: '待处理', label: '待处理', tone: 'pending', count: stats.value?.byStatus?.['待处理'] ?? 0 },
  { key: '进行中', label: '进行中', tone: 'doing', count: stats.value?.byStatus?.['进行中'] ?? 0 },
  { key: '已闭环', label: '已闭环', tone: 'closed', count: stats.value?.byStatus?.['已闭环'] ?? 0 },
  { key: 'overdue', label: '超期', tone: 'overdue', count: stats.value?.overdue ?? 0 },
]);

const modalTitle = computed(() => ({
  create: '新建整改工单',
  edit: `分派 / 编辑 · ${form.rw || ''}`,
  feedback: `整改反馈 · ${form.rw || ''}`,
  verify: `效果验证 · ${form.rw || ''}`,
  close: `关闭并回流知识库 · ${form.rw || ''}`,
}[modalMode.value] || '整改工单'));
const modalSubmitText = computed(() => ({
  create: '创建工单',
  edit: '保存修改',
  feedback: '提交反馈',
  verify: '提交验证',
  close: '确认闭环',
}[modalMode.value] || '提交'));

function showFlash(message) {
  flash.value = message;
  if (flashTimer) clearTimeout(flashTimer);
  flashTimer = setTimeout(() => { flash.value = ''; }, 5000);
}

function dataSourceLabel(ds) {
  return { mes: 'MES 历史', platform: '平台工单', overlay: 'MES 已平台更新' }[ds] || ds || '—';
}
function dataSourceTag(ds) {
  return { mes: 'tag-gray', platform: 'tag-blue', overlay: 'tag-yellow' }[ds] || 'tag-gray';
}
function statusTag(r) {
  if (r.closed) return 'tag-green';
  if (r.overdue) return 'tag-red';
  return 'tag-yellow';
}
function evidenceTag(status) {
  if (['chained', 'verified'].includes(status)) return 'tag-green';
  if (status === 'failed' || status === 'mismatch') return 'tag-red';
  if (status === 'pending') return 'tag-yellow';
  return 'tag-blue';
}
function eventLabel(action) {
  return {
    created: '创建', assigned: '分派', feedback: '整改反馈', verified: '效果验证',
    kb_synced: '知识回流', closed: '闭环', updated: '更新',
  }[action] || action || '操作';
}
function eventPayloadText(e) {
  const p = e && e.payload;
  if (!p || typeof p !== 'object') return '';
  if (e.action === 'verified') {
    const parts = [];
    if (p.metric) parts.push(p.metric);
    if (p.before !== undefined && p.after !== undefined) parts.push(`${p.before} → ${p.after}`);
    if (p.passed !== undefined) parts.push(p.passed ? '通过' : '不通过');
    return parts.join(' · ');
  }
  if (e.action === 'closed' || e.action === 'kb_synced') {
    return p.kbDocId ? `知识库文档：${p.kbDocId}` : '';
  }
  if (e.action === 'created' || e.action === 'updated' || e.action === 'assigned') {
    const changed = p && typeof p === 'object' ? Object.keys(p).filter((k) => !['source', 'link_type', 'link_ref', 'supplier_code', 'owner_type'].includes(k)) : [];
    return changed.length ? `变更字段：${changed.join('、')}` : '';
  }
  return '';
}

function queryParams() {
  const p = {
    page: page.value,
    page_size: pageSize,
    keyword: filters.keyword || undefined,
    source: filters.source || undefined,
    dept: filters.dept || undefined,
    data_source: filters.dataSource || undefined,
    owner_type: filters.ownerType || undefined,
    d8_stage: filters.d8Stage || undefined,
    start: filters.start || undefined,
    end: filters.end || undefined,
  };
  if (statusFilter.value === 'overdue') {
    p.overdue = 1;
  } else if (statusFilter.value !== 'all') {
    p.status = statusFilter.value;
  }
  return p;
}

function statsParams() {
  return {
    days: 3650,
    source: filters.source || undefined,
    dept: filters.dept || undefined,
    data_source: filters.dataSource || undefined,
    start: filters.start || undefined,
    end: filters.end || undefined,
  };
}

async function loadStats() {
  statsLoading.value = true;
  try {
    stats.value = await getRectifyStats(statsParams());
  } catch (e) {
    stats.value = null;
  } finally {
    statsLoading.value = false;
  }
}

async function load() {
  loading.value = true;
  err.value = '';
  try {
    const data = await getRectify(queryParams());
    const list = Array.isArray(data) ? data : [];
    rows.value = list;
    const meta = pageMeta(data) || {};
    total.value = Number(meta.total ?? list.length);
    if (meta.pages && page.value > Number(meta.pages)) {
      page.value = Number(meta.pages);
    }
  } catch (e) {
    rows.value = [];
    err.value = (e && e.message) || '整改工单加载失败';
  } finally {
    loading.value = false;
  }
}

async function refreshAll() {
  await Promise.all([loadStats(), load()]);
}

function applyFilters() {
  page.value = 1;
  refreshAll();
}

function resetFilters() {
  Object.assign(filters, {
    keyword: '', source: '', dept: '', dataSource: '', ownerType: '',
    d8Stage: '', start: '', end: '',
  });
  statusFilter.value = 'all';
  page.value = 1;
  refreshAll();
}

function setStatus(key) {
  statusFilter.value = key || 'all';
  page.value = 1;
  load();
}

function changePage(next) {
  page.value = Math.max(1, Number(next) || 1);
  load();
}

function setRwQuery(rw) {
  try {
    const q = { ...route.query };
    if (rw) q.rw = rw;
    else delete q.rw;
    router.replace({ path: '/rectify', query: q }).catch(() => {});
  } catch { /* 忽略 */ }
}

async function openDetail(rw) {
  if (!rw) return;
  detailOpen.value = true;
  detailLoading.value = true;
  detailErr.value = '';
  detail.value = { rw, events: [] };
  setRwQuery(rw);
  try {
    detail.value = await getRectifyDetail(rw);
  } catch (e) {
    detailErr.value = (e && e.message) || '工单详情加载失败';
  } finally {
    detailLoading.value = false;
  }
}

function closeDetail() {
  detailOpen.value = false;
  detail.value = null;
  detailErr.value = '';
  setRwQuery(null);
}

function resetForm(extra = {}) {
  for (const key of Object.keys(form)) delete form[key];
  Object.assign(form, {
    rw: '', source: '缺陷', problem_desc: '', resp_dept: '', resp_person: '',
    measure: '', plan_finish: '', link_type: '', link_ref: '', supplier_code: '',
    owner_type: '内部', d8_stage: '', d8_due: '', note: '',
    actual_finish: '', result: '通过', metric: '', before: '', after: '',
    verify_result: '', feedback_kb: '是', version: null,
    ...extra,
  });
  modalErr.value = '';
}

function openCreate() {
  resetForm();
  modalMode.value = 'create';
}

function openAction(mode, r) {
  const d = detail.value && detail.value.rw === r.rw ? detail.value : r;
  resetForm({
    rw: d.rw,
    problem: d.problem || '',
    source: d.source || '缺陷',
    problem_desc: d.problem || '',
    resp_dept: d.dept || '',
    resp_person: d.person || '',
    measure: d.measure || '',
    plan_finish: d.plan || '',
    supplier_code: d.supplierCode || '',
    owner_type: d.ownerType || '内部',
    d8_stage: d.d8Stage || '',
    d8_due: d.d8Due || '',
    version: d.version ?? null,
    verify_result: d.verify || '',
    feedback_kb: d.kb === '是' ? '是' : '是',
  });
  modalMode.value = mode;
}

function closeModal() {
  if (busy.value) return;
  modalMode.value = '';
  modalErr.value = '';
}

function numberOrNull(value) {
  if (value === '' || value === null || value === undefined) return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

async function submitModal() {
  if (busy.value) return;
  modalErr.value = '';
  busy.value = true;
  try {
    let saved = null;
    if (modalMode.value === 'create') {
      if (!form.problem_desc.trim()) throw new Error('问题描述不能为空');
      saved = await createRectify({
        source: form.source || '缺陷',
        problem_desc: form.problem_desc.trim(),
        resp_dept: form.resp_dept || null,
        resp_person: form.resp_person || null,
        measure: form.measure || null,
        plan_finish: form.plan_finish || null,
        link_type: form.link_type || null,
        link_ref: form.link_ref || null,
        supplier_code: form.supplier_code || null,
        owner_type: form.owner_type || '内部',
        d8_stage: form.d8_stage || null,
        d8_due: form.d8_due || null,
      });
      showFlash(`已创建整改工单 ${saved.rw}`);
    } else if (modalMode.value === 'edit') {
      saved = await updateRectify(form.rw, {
        resp_dept: form.resp_dept || null,
        resp_person: form.resp_person || null,
        measure: form.measure || null,
        plan_finish: form.plan_finish || null,
        supplier_code: form.supplier_code || null,
        owner_type: form.owner_type || '内部',
        d8_stage: form.d8_stage || null,
        d8_due: form.d8_due || null,
        note: form.note || null,
        version: form.version ?? null,
      });
      showFlash(`工单 ${form.rw} 已更新`);
    } else if (modalMode.value === 'feedback') {
      if (!form.measure || !form.measure.trim()) throw new Error('整改措施不能为空');
      saved = await feedbackRectify(form.rw, {
        measure: form.measure.trim(),
        actual_finish: form.actual_finish || null,
        note: form.note || null,
      });
      showFlash(`工单 ${form.rw} 反馈已提交`);
    } else if (modalMode.value === 'verify') {
      saved = await verifyRectify(form.rw, {
        result: form.result || '通过',
        metric: form.metric || null,
        before: numberOrNull(form.before),
        after: numberOrNull(form.after),
        verify_result: form.verify_result || null,
      });
      showFlash(`工单 ${form.rw} 验证结果：${saved.passed ? '通过' : '不通过'}`);
    } else if (modalMode.value === 'close') {
      saved = await closeRectify(form.rw, {
        actual_finish: form.actual_finish || null,
        verify_result: form.verify_result || null,
        feedback_kb: form.feedback_kb || '是',
      });
      showFlash(saved.kbDocId ? `工单 ${form.rw} 已关闭并回流知识库（${saved.kbDocId}）` : `工单 ${form.rw} 已关闭`);
    }
    modalMode.value = '';
    if (saved && saved.rw) {
      detailOpen.value = true;
      detail.value = saved;
      setRwQuery(saved.rw);
      detailErr.value = '';
    }
    await refreshAll();
  } catch (e) {
    modalErr.value = (e && e.message) || '操作失败';
  } finally {
    busy.value = false;
  }
}

function goSource(row) {
  const type = row.linkType;
  const dest = {
    alarm: '/alarm',
    supplier_alert: '/supplier/baolong',
    spc: '/spc/chart',
    equipment: '/maintenance/health',
    trace: '/trace/backward',
    inspection: '/inspect/result',
  }[type];
  if (dest) router.push(dest).catch(() => {});
  else showFlash(`关联对象：${type || '-'} ${row.linkRef || ''}`);
}
function sourceLinkLabel(row) {
  const label = {
    alarm: '告警', supplier_alert: '供应商预警', spc: 'SPC 判异',
    equipment: '设备', trace: '追溯', inspection: '巡检',
  }[row.linkType] || row.linkType || '关联对象';
  return `${label} · ${row.linkRef || '—'} →`;
}
function goKnowledge() { router.push('/knowledge/fmea').catch(() => {}); }
function goEvidence() { router.push('/blockchain').catch(() => {}); }

onMounted(async () => {
  await refreshAll();
  const rw = route.query.rw;
  if (typeof rw === 'string' && rw.trim()) openDetail(rw.trim());
});

onUnmounted(() => {
  if (flashTimer) clearTimeout(flashTimer);
});
</script>

<style scoped>
.rectify-page { display: flex; flex-direction: column; gap: 12px; }
.rectify-kpis { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: 10px; }
.rectify-kpis .kpi-card { padding: 12px 14px; }
.rectify-kpis .kpi-sub { margin-top: 3px; font-size: 11px; color: var(--text-dim); line-height: 1.4; }
.rectify-kpis .kpi-alarm .kpi-value { color: var(--alarm); }
.rectify-warn {
  padding: 8px 12px; border-radius: var(--r-sm); border: 1px solid rgba(235, 97, 0, 0.35);
  background: rgba(235, 97, 0, 0.08); color: #9a4a00; font-size: 12px;
}
.rectify-title { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.rectify-title-actions { display: flex; align-items: center; gap: 8px; }
.rectify-readonly-tip {
  margin: 8px 0; padding: 8px 12px; border-radius: var(--r-sm);
  border: 1px solid rgba(82, 119, 158, 0.3); background: var(--c-primary-05);
  color: var(--c-text-2); font-size: 12px; line-height: 1.6;
}
.rectify-flash {
  margin: 8px 0; padding: 8px 12px; border-radius: var(--r-sm);
  background: rgba(27, 168, 110, 0.1); border: 1px solid rgba(27, 168, 110, 0.3);
  color: #146c43; font-size: 13px;
}
.rectify-table-wrap { overflow-x: auto; }
.rectify-table { width: 100%; min-width: 1080px; }
.rectify-table td { font-size: 12px; vertical-align: top; }
.rectify-table th { font-size: 12px; white-space: nowrap; }
.rectify-row { cursor: pointer; }
.rectify-row:hover { background: var(--c-primary-05); }
.rectify-rw { font-weight: 700; white-space: nowrap; }
.rectify-problem { max-width: 260px; overflow: hidden; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; }
.rectify-date { white-space: nowrap; font-size: 12px; }
.rectify-overdue { margin-top: 3px; font-size: 11px; color: var(--alarm); font-weight: 600; }
.rectify-verify { max-width: 170px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rectify-tags { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 4px; }
.rectify-ops { white-space: nowrap; }
.rectify-ops .btn { margin: 1px 2px; padding: 2px 6px; min-height: 24px; font-size: 11px; }
.rectify-detail-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; padding-bottom: 12px; border-bottom: 1px solid var(--c-line); margin-bottom: 14px; }
.rectify-detail-rw { font-size: 18px; font-weight: 700; font-family: var(--font-num); }
.rectify-detail-badges { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
.rectify-detail-actions { margin-left: auto; display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
.rectify-info-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px 16px; }
.rectify-field { min-width: 0; }
.rectify-field--wide { grid-column: 1 / -1; }
.rectify-field > span { display: block; font-size: 11px; color: var(--text-dim); margin-bottom: 3px; }
.rectify-field > b, .rectify-field > p { margin: 0; font-size: 13px; line-height: 1.65; color: var(--c-text-1); font-weight: 500; word-break: break-word; }
.rectify-field--wide > p { white-space: pre-wrap; }
.rectify-link { color: var(--c-primary); text-decoration: none; margin-left: 6px; font-weight: 600; }
.rectify-link:hover { text-decoration: underline; }
.rectify-timeline { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.rectify-event { padding: 9px 12px; border-radius: var(--r-sm); background: var(--c-bg-fill); border-left: 3px solid var(--c-primary); }
.rectify-event--closed { border-left-color: var(--c-success); }
.rectify-event--verified { border-left-color: var(--c-warning); }
.rectify-event--feedback { border-left-color: var(--c-primary); }
.rectify-event--kb_synced { border-left-color: #7c3aed; }
.rectify-event-head { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; font-size: 12px; }
.rectify-event-action { font-weight: 700; color: var(--c-text-1); }
.rectify-event-note { margin-top: 4px; font-size: 12px; line-height: 1.6; white-space: pre-wrap; color: var(--c-text-1); }
.rectify-event-payload { margin-top: 3px; font-size: 11px; color: var(--text-dim); }
.rectify-form { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px 14px; }
.rectify-form label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--c-text-2); }
.rectify-form-wide { grid-column: 1 / -1; }
.rectify-form textarea { resize: vertical; min-height: 60px; padding-top: 6px; }
.rectify-form-ticket { grid-column: 1 / -1; padding: 8px 10px; border-radius: var(--r-sm); background: var(--c-bg-fill); font-size: 12px; }
.rectify-form-tip { grid-column: 1 / -1; margin: 0; font-size: 12px; color: var(--text-dim); line-height: 1.6; }
.rectify-form-actions { grid-column: 1 / -1; display: flex; justify-content: flex-end; gap: 10px; margin-top: 4px; }
.rectify-error { color: var(--alarm); font-size: 13px; padding: 6px 0; }
/* 状态统计显著卡片 */
.rectify-status-tabs {
  display: grid; grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 10px; margin: 12px 0 4px;
}
.rectify-status-tab {
  position: relative; display: flex; flex-direction: column; align-items: flex-start;
  gap: 2px; padding: 12px 16px 11px; cursor: pointer; overflow: hidden;
  border: 2px solid var(--c-line-strong); border-radius: 12px;
  background: var(--c-surface); text-align: left;
  transition: border-color 0.18s, background 0.18s, box-shadow 0.18s, transform 0.18s;
}
.rectify-status-tab::before {
  content: ''; position: absolute; left: 0; top: 0; bottom: 0; width: 4px;
  background: var(--c-line-strong); transition: background 0.18s;
}
.rectify-status-tab:hover { transform: translateY(-1px); border-color: var(--c-primary); }
.rectify-status-count {
  font-family: var(--font-num); font-size: 30px; line-height: 1.1; font-weight: 700;
  color: var(--c-text-1);
}
.rectify-status-label { font-size: 13px; font-weight: 600; color: var(--c-text-2); letter-spacing: 0.02em; }
.rectify-status-tab--pending .rectify-status-count { color: #c96a00; }
.rectify-status-tab--pending::before { background: var(--c-warning); opacity: 0.55; }
.rectify-status-tab--doing .rectify-status-count { color: var(--c-primary); }
.rectify-status-tab--doing::before { background: var(--c-primary); opacity: 0.55; }
.rectify-status-tab--closed .rectify-status-count { color: var(--c-success); }
.rectify-status-tab--closed::before { background: var(--c-success); opacity: 0.55; }
.rectify-status-tab--overdue .rectify-status-count { color: var(--c-danger); }
.rectify-status-tab--overdue::before { background: var(--c-danger); opacity: 0.55; }
.rectify-status-tab.active {
  transform: translateY(-1px);
  box-shadow: 0 8px 20px rgba(82, 119, 158, 0.18);
}
.rectify-status-tab.active::before { opacity: 1; width: 5px; }
.rectify-status-tab--all.active { border-color: var(--c-primary); background: linear-gradient(135deg, var(--c-primary-10), #fff); }
.rectify-status-tab--all.active::before { background: var(--c-primary); }
.rectify-status-tab--pending.active { border-color: var(--c-warning); background: linear-gradient(135deg, rgba(235, 97, 0, 0.13), #fff); box-shadow: 0 8px 20px rgba(235, 97, 0, 0.16); }
.rectify-status-tab--doing.active { border-color: var(--c-primary); background: linear-gradient(135deg, var(--c-primary-10), #fff); }
.rectify-status-tab--closed.active { border-color: var(--c-success); background: linear-gradient(135deg, rgba(27, 168, 110, 0.12), #fff); box-shadow: 0 8px 20px rgba(27, 168, 110, 0.16); }
.rectify-status-tab--overdue.active { border-color: var(--c-danger); background: linear-gradient(135deg, rgba(204, 0, 12, 0.11), #fff); box-shadow: 0 8px 20px rgba(204, 0, 12, 0.16); }
.rectify-status-tab.active .rectify-status-label { color: var(--c-text-1); }
@media (max-width: 900px) {
  .rectify-status-tabs { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
@media (max-width: 560px) {
  .rectify-status-tabs { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}

@media (max-width: 1200px) {
  .rectify-kpis { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .rectify-info-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 720px) {
  .rectify-kpis, .rectify-info-grid, .rectify-form { grid-template-columns: 1fr; }
  .rectify-detail-actions { margin-left: 0; }
}
</style>
