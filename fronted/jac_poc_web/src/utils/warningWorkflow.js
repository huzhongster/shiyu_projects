/**
 * 预警工单闭环通用前端工具（报警中心 / 预警工单页共用）。
 */
export function nextRequestId(prefix = 'wt') {
  const rnd = (typeof crypto !== 'undefined' && crypto.randomUUID)
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  return `${prefix}-${rnd}`.slice(0, 72);
}

export function errMsg(e) {
  if (e && e.message) return e.message;
  return String(e || '请求失败');
}

export function toApiTime(v) {
  if (!v) return undefined;
  const s = String(v).trim().replace('T', ' ');
  if (/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$/.test(s)) return `${s}:00`;
  return s;
}

export function addDays(dateText, days) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(dateText || '');
  if (!m) return dateText || '';
  const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  d.setDate(d.getDate() + days);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

export function shortTime(text) {
  if (!text) return '—';
  return String(text).replace(/^(\d{4})-/, '$1-').slice(5, 16);
}

export function statusTone(status) {
  return {
    待处理: 'tag-yellow',
    处理中: 'tag-blue',
    已派单: 'tag-blue',
    已闭环: 'tag-green',
  }[status] || 'tag-gray';
}

export function dueLabel(t, row) {
  if (!row || row.remainingMinutes == null) return '—';
  const n = Math.abs(Number(row.remainingMinutes));
  const d = Math.floor(n / 1440);
  const h = Math.floor((n % 1440) / 60);
  const m = n % 60;
  const span = d ? `${d}天${h}小时` : (h ? `${h}小时${m}分钟` : `${m}分钟`);
  return row.overdue ? t('已超时 {s}', { s: span }) : t('剩余 {s}', { s: span });
}

export function channelLabel(t, ch) {
  return {
    feishu: t('飞书'),
    feishu_chat: t('飞书群'),
    feishu_webhook: t('飞书群'),
    webhook: 'Webhook',
    email: t('邮件'),
    sms: t('短信'),
  }[ch] || ch || '—';
}

export function channelSummary(t, u) {
  if (!u) return '';
  if (Array.isArray(u.channelLabels) && u.channelLabels.length) return u.channelLabels.join(' + ');
  const c = u.channels || {};
  return [c.feishu ? t('飞书') : '', c.email ? t('邮件') : '', c.sms ? t('短信') : '']
    .filter(Boolean).join(' + ');
}

export function notifyTone(status) {
  return {
    sent: 'tag-green', pending: 'tag-blue', sending: 'tag-blue',
    failed: 'tag-yellow', dead: 'tag-red', blocked: 'tag-red',
    unknown: 'tag-yellow', cancelled: 'tag-gray', skipped: 'tag-gray',
  }[status] || 'tag-gray';
}

export function actionLabel(t, action) {
  return {
    created: t('生成工单'),
    confirmed: t('确认并认领'),
    dispatched: t('派单'),
    closed: t('闭环'),
    reopened: t('回撤闭环'),
    returned: t('超时退回'),
    reassigned: t('转派'),
    suppressed: t('区域静默'),
    unsuppressed: t('恢复抑制'),
  }[action] || action || '—';
}

export function sourceLabel(t, source) {
  return {
    claim: t('本人认领'),
    dispatch_manual: t('人工派单'),
    dispatch_recommended: t('推荐采用'),
    reassign: t('转派'),
    returned: t('超时退回'),
    legacy: t('历史数据'),
  }[source] || '';
}

export function evidenceJump(t, row) {
  if (!row) return null;
  const target = row.evidenceTarget || {};
  if (target.type === 'ts' && target.entity && target.param) {
    const query = {
      entity: target.entity,
      param: target.param,
      mode: 'replay',
      at: row.windowEnd || row.occurredAt || '',
      win: '60',
      scope: 'focus',
    };
    return { label: t('查看设备异常'), path: '/maintenance/tsanomaly', query };
  }
  if (target.type === 'spc' && target.pointKey) {
    return { label: t('查看点位控制图'), path: '/spc/chart', query: { point: target.pointKey } };
  }
  if (target.type === 'pdm' && target.deviceCode) {
    return { label: t('查看设备健康详情'), path: '/maintenance/health', query: { q: target.deviceCode } };
  }
  if (row.kind === 'rectify' && row.rwNo) {
    return { label: t('查看关联整改工单'), path: '/rectify', query: { rw: row.rwNo } };
  }
  return null;
}
