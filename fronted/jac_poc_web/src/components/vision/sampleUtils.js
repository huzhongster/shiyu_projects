/**
 * 视觉样本管理纯函数工具：标注框归一化、可视化编辑转换、颜色与校验。
 * 不依赖 DOM（除 parseAnnotationText 的 XML 解析外），便于 node --test 覆盖。
 */
const BOX_COLORS = [
  '#d92d20', '#2563eb', '#059669', '#d97706', '#7c3aed',
  '#db2777', '#0891b2', '#4d7c0f', '#b45309', '#475569',
];

export function normalizeBoxes(raw) {
  let val = raw;
  if (typeof val === 'string') {
    try { val = JSON.parse(val); } catch { val = []; }
  }
  if (val && !Array.isArray(val) && typeof val === 'object') {
    val = val.boxes || val.Boxes || val.items || [];
  }
  return Array.isArray(val) ? val : [];
}

export function boxVal(box, lower, upper) {
  if (!box || typeof box !== 'object') return 0;
  const val = box[lower] != null ? box[lower] : box[upper];
  const num = Number(val);
  return Number.isFinite(num) ? num : 0;
}

export function boxLabel(box) {
  if (!box || typeof box !== 'object') return '-';
  const label = String(box.label ?? box.Label ?? '').trim() || '-';
  const score = box.score != null ? box.score : box.Score;
  if (score == null || !Number.isFinite(Number(score))) return label;
  return `${label} (${Number(score).toFixed(3)})`;
}

export function boxesToEditor(raw) {
  return normalizeBoxes(raw).map((b) => {
    const label = String(b?.label ?? b?.Label ?? '').trim();
    const score = b?.score ?? b?.Score;
    const rawBox = b?.box || b?.Box || b || {};
    const angle = rawBox?.angle ?? b?.angle ?? b?.Angle;
    const box = {
      x: boxVal(rawBox, 'x', 'X'),
      y: boxVal(rawBox, 'y', 'Y'),
      width: boxVal(rawBox, 'width', 'Width'),
      height: boxVal(rawBox, 'height', 'Height'),
    };
    if (angle != null && Number.isFinite(Number(angle))) box.angle = Number(angle);
    const out = { label: label || 'defect', box };
    if (score != null && Number.isFinite(Number(score))) out.score = Number(score);
    return out;
  });
}

export function editorToBoxes(boxes) {
  return (Array.isArray(boxes) ? boxes : []).map((b) => {
    const out = {
      label: String(b?.label || 'defect').trim() || 'defect',
      box: {
        x: Math.round(Number(b?.box?.x) || 0),
        y: Math.round(Number(b?.box?.y) || 0),
        width: Math.round(Number(b?.box?.width) || 0),
        height: Math.round(Number(b?.box?.height) || 0),
      },
    };
    if (b?.score != null && Number.isFinite(Number(b.score))) out.score = Number(b.score);
    if (b?.box?.angle != null && Number.isFinite(Number(b.box.angle))) out.box.angle = Number(b.box.angle);
    return out;
  });
}

export function boxesToJson(boxes) {
  return JSON.stringify(editorToBoxes(boxes), null, 2);
}

export function parseAnnotationJson(text) {
  const raw = String(text ?? '').trim();
  if (!raw) return { boxes: [], error: '' };
  let parsed;
  try {
    parsed = JSON.parse(raw);
  } catch (e) {
    return { boxes: [], error: `JSON 格式错误：${e.message}` };
  }
  if (!Array.isArray(parsed)) return { boxes: [], error: '标注 JSON 必须是数组' };
  const boxes = boxesToEditor(parsed);
  const error = validateEditorBoxes(boxes);
  return { boxes, error };
}

export function validateEditorBoxes(boxes, width, height) {
  if (!Array.isArray(boxes)) return '标注框数据必须是数组';
  for (let i = 0; i < boxes.length; i += 1) {
    const b = boxes[i];
    if (!b || typeof b !== 'object') return `第 ${i + 1} 个框格式不正确`;
    if (!String(b.label || '').trim()) return `第 ${i + 1} 个框缺少标签`;
    const box = b.box || {};
    const vals = [box.x, box.y, box.width, box.height].map(Number);
    if (vals.some((n) => !Number.isFinite(n))) return `第 ${i + 1} 个框坐标不是数字`;
    if (vals[2] <= 0 || vals[3] <= 0) return `第 ${i + 1} 个框宽高必须大于 0`;
    if (width > 0 && vals[0] + vals[2] > width + 1) return `第 ${i + 1} 个框超出图片宽度`;
    if (height > 0 && vals[1] + vals[3] > height + 1) return `第 ${i + 1} 个框超出图片高度`;
    if (vals[0] < 0 || vals[1] < 0) return `第 ${i + 1} 个框坐标不能为负`;
  }
  return '';
}

export function clampBox(box, width, height) {
  const w = Math.max(0, Number(width) || 0);
  const h = Math.max(0, Number(height) || 0);
  let x = Number(box?.x) || 0;
  let y = Number(box?.y) || 0;
  let bw = Math.max(1, Number(box?.width) || 0);
  let bh = Math.max(1, Number(box?.height) || 0);
  if (w > 0) {
    bw = Math.min(bw, w);
    x = Math.max(0, Math.min(x, w - bw));
  } else {
    x = Math.max(0, x);
  }
  if (h > 0) {
    bh = Math.min(bh, h);
    y = Math.max(0, Math.min(y, h - bh));
  } else {
    y = Math.max(0, y);
  }
  return { ...box, x, y, width: bw, height: bh };
}

export function labelColor(label, index = 0) {
  const text = String(label || '').trim();
  if (!text) return BOX_COLORS[index % BOX_COLORS.length];
  let hash = 0;
  for (let i = 0; i < text.length; i += 1) {
    hash = ((hash << 5) - hash + text.charCodeAt(i)) | 0;
  }
  return BOX_COLORS[Math.abs(hash) % BOX_COLORS.length];
}

export function formatBytes(value) {
  const n = Number(value) || 0;
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(2)} MB`;
}

export function fileStem(name) {
  const base = String(name || '').split(/[\\/]/).pop() || '';
  const idx = base.lastIndexOf('.');
  return (idx > 0 ? base.slice(0, idx) : base).toLowerCase();
}

export async function parseAnnotationText(text, filename = '') {
  const raw = String(text ?? '');
  const name = String(filename || '').toLowerCase();
  if (name.endsWith('.json')) {
    try {
      const parsed = JSON.parse(raw || '[]');
      const boxes = boxesToEditor(parsed);
      if (Array.isArray(parsed) || (parsed && typeof parsed === 'object')) {
        return { boxes, error: '' };
      }
      return { boxes: [], error: '标注 JSON 格式不正确' };
    } catch (e) {
      return { boxes: [], error: `JSON 解析失败：${e.message}` };
    }
  }
  try {
    if (typeof DOMParser === 'undefined') {
      return { boxes: [], error: '当前环境不支持 XML 预览' };
    }
    const doc = new DOMParser().parseFromString(raw, 'application/xml');
    if (doc.querySelector('parsererror')) return { boxes: [], error: 'XML 解析失败' };
    const boxes = Array.from(doc.querySelectorAll('object')).map((obj) => {
      const get = (tag) => Number(String(obj.querySelector(tag)?.textContent || '').trim()) || 0;
      return {
        label: String(obj.querySelector('name')?.textContent || 'defect').trim() || 'defect',
        box: { x: get('xmin'), y: get('ymin'), width: Math.max(0, get('xmax') - get('xmin')), height: Math.max(0, get('ymax') - get('ymin')) },
      };
    });
    return { boxes, error: boxes.length ? '' : '未解析到标注框' };
  } catch (e) {
    return { boxes: [], error: `XML 解析失败：${e.message}` };
  }
}
