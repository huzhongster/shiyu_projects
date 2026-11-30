# -*- coding: utf-8 -*-
"""
fmg-mes 技能族共享库：以 HSMES_FengMei_SH_MP 数据库字典（data_dict.json）为唯一事实来源。
纯标准库实现，不依赖数据库连接。

被 fmg-mes-* 各技能的 scripts 通过 _bootstrap() 引入。
"""
import json
import os
import re
import statistics
import sys
from datetime import datetime

# ---------------------------------------------------------------- 字典加载

AUDIT_COLS = {
    'Id', 'ID', 'id', 'CreaterID', 'CreaterId', 'CreateTime', 'ModifierID',
    'ModifierId', 'ModifyTime', 'IsDeleted', 'CreaterName', 'ModifierName',
    'Remark', 'RowVersion', 'row_version', 'created_at', 'updated_at', 'deleted_at',
}

_DICT = None


def _dict_path():
    p = os.environ.get('FMGMES_DICT')
    if p and os.path.exists(p):
        return p
    here = os.path.dirname(os.path.abspath(__file__))
    cands = [
        os.path.join(here, '..', 'assets', 'data_dict.json'),
        os.path.join(here, '..', '..', 'fmg-mes-dict', 'assets', 'data_dict.json'),
        os.path.join(here, '..', '..', '..', 'data_dict.json'),
    ]
    for c in cands:
        c = os.path.normpath(c)
        if os.path.exists(c):
            return c
    raise SystemExit('找不到 data_dict.json，请设置环境变量 FMGMES_DICT 指向字典文件')


def load(force=False):
    global _DICT
    if _DICT is None or force:
        with open(_dict_path(), encoding='utf-8') as f:
            _DICT = json.load(f)
    return _DICT


def tables():
    return [t for t in load() if t.get('columns')]


def short(name):
    return name.replace('dbo.', '').strip()


def get(name):
    """按表名取表（容忍大小写、忽略 dbo. 前缀、支持模糊唯一匹配）"""
    name = short(name)
    ts = tables()
    for t in ts:
        if short(t['table']).lower() == name.lower():
            return t
    hits = [t for t in ts if name.lower() in short(t['table']).lower()]
    if len(hits) == 1:
        return hits[0]
    if hits:
        raise SystemExit('表名不唯一：%s -> %s' % (name, ', '.join(short(h['table']) for h in hits[:8])))
    raise SystemExit('表不存在：%s（用 mes.py search 关键词 检索）' % name)


def cols(name, with_audit=True):
    t = get(name)
    return t['columns'] if with_audit else [c for c in t['columns'] if c['name'] not in AUDIT_COLS]


# ---------------------------------------------------------------- 检索

def search(kw):
    """同时搜表名/表注释/列名/列注释，返回 (tables, columns)"""
    kw_l = kw.lower()
    tt, cc = [], []
    for t in tables():
        if kw_l in short(t['table']).lower() or kw_l in (t['comment'] or '').lower():
            tt.append(t)
        for c in t['columns']:
            if kw_l in c['name'].lower() or kw_l in (c['comment'] or '').lower():
                cc.append((t, c))
    return tt, cc


def column_index():
    """列名 -> [(table, column)]，用于关系推断"""
    idx = {}
    for t in tables():
        for c in t['columns']:
            idx.setdefault(c['name'], []).append((t, c))
    return idx


# ---------------------------------------------------------------- 业务主键与关系

KEY_PRIORITY = [
    'BatteryPackCode', 'ModuleBarcode', 'cell_barcode', 'Barcode', 'MaterialBarcode',
    'WorkOrderCode', 'OrderCode', 'RouteCode', 'ProcessCode', 'StationCode',
    'EquipmentCode', 'LotNo', 'CustomerPartNo', 'ProductCode', 'Code',
]


def business_key(name):
    """推断表的业务主键（非 Id 的天然键）"""
    cs = {c['name'] for c in get(name)['columns']}
    for k in KEY_PRIORITY:
        if k in cs:
            return k
    for c in get(name)['columns']:
        if c['name'].endswith('Code') and c['name'] not in AUDIT_COLS:
            return c['name']
    return None


# 业务主键所属的“主数据表”：该表以该列作为主键语义
MASTER_HINTS = {
    'BatteryPackCode': 'dbo.Pack_BatteryPackInfo',
    'ModuleBarcode': 'dbo.Module_ModuleInfo',
    'cell_barcode': 'dbo.Module_CellIncomingData',
    'WorkOrderCode': 'dbo.Factory_WorkOrder',
    'OrderCode': 'dbo.Factory_WorkOrder',
    'RouteCode': 'dbo.Pack_Route',
    'BomCode': 'dbo.Factory_BomMain',
    'MaterialCode': 'dbo.Factory_Material',
    'MaterialBarcode': 'dbo.Pack_BatteryMaterial',
    'CustomerPartNo': 'dbo.Factory_WorkOrderType',
    'LotNo': 'dbo.Pack_BatteryMaterialBatch',
    'RecipeID': 'dbo.Pack_StationParam',
    'RecipeCode': 'dbo.Module_OcvRecipe',
    'ExecutionId': 'dbo.Pack_RouteProcessLifeCycle',
    'StationVisitId': 'dbo.Pack_RouteProcessLifeCycle',
    'TrolleyCode': 'dbo.Pack_StationCrossInfo',
    'AGVCode': 'dbo.Pack_StationCrossInfo',
    'StationCode': 'dbo.Pack_StationParam',
    'EquipmentCode': 'dbo.Pack_EquipmentStatus',
    'ProcessCode': 'dbo.Pack_RouteProcess',
    'ProcessId': 'dbo.Pack_RouteProcess',
    'RouteProcessID': 'dbo.Pack_RouteProcess',
    'RouteID': 'dbo.Pack_Route',
    'ProcessID': 'dbo.Pack_RouteProcess',
    'StationParamId': 'dbo.Pack_StationParam',
    'TemplateId': 'dbo.Print_Template',
    'template_id': 'dbo.Print_Template',
    'template_version_id': 'dbo.Print_TemplateVersion',
    'printer_id': 'dbo.Print_Printer',
    'job_id': 'dbo.Print_Job',
    'source_job_id': 'dbo.Print_Job',
    'OperatorCode': 'dbo.SYS_Employee',
    'OperateCode': 'dbo.SYS_Employee',
    'RoleID': 'dbo.SYS_Role',
    'MenuID': 'dbo.SYS_Menu',
    'UserID': 'dbo.SYS_Employee',
}


def relations(prefix=None):
    """根据同名业务列推断表间关系，返回 [(child, col, parent, confidence)]"""
    idx = column_index()
    out = []
    for cname, hits in idx.items():
        if len(hits) < 2:
            continue
        if cname in ('Code', 'ID', 'id', 'Name', 'Type', 'Status', 'Sort', 'Result'):
            continue
        parent = MASTER_HINTS.get(cname)
        if parent:
            try:
                get(parent)
            except SystemExit:
                parent = None
        if not parent:
            # 退化为“最像主数据的表”：含该列且列名等于其 business_key
            for t, c in hits:
                if business_key(t['table']) == cname:
                    parent = t['table']
                    break
        if not parent:
            continue
        for t, c in hits:
            if short(t['table']) == short(parent):
                continue
            if prefix and not short(t['table']).startswith(prefix):
                continue
            conf = 'high' if cname in MASTER_HINTS else 'medium'
            out.append((short(t['table']), cname, short(parent), conf))
    seen, uniq = set(), []
    for r in sorted(out):
        if r not in seen:
            seen.add(r)
            uniq.append(r)
    return uniq


# ---------------------------------------------------------------- SQL 生成

def qi(name):
    """SQL Server 标识符加方括号"""
    return '[%s]' % name


def sql_select(name, columns=None, where=None, order=None, top=None, alias=None):
    t = get(name)
    tn = short(t['table'])
    if columns and columns != '*':
        sel = ',\n       '.join(qi(c) for c in columns)
    else:
        sel = '*'
    sql = 'SELECT %s%s\nFROM %s%s' % (
        ('TOP %d ' % top) if top else '', sel, qi(tn), (' AS ' + alias) if alias else '')
    if where:
        sql += '\nWHERE ' + where
    if order:
        sql += '\nORDER BY ' + order
    return sql + ';'


def sql_paged(name, order_by, page=1, size=50, where=None):
    """SQL Server 2012+ OFFSET/FETCH 分页"""
    t = get(name)
    tn = short(t['table'])
    sql = 'SELECT *\nFROM %s' % qi(tn)
    if where:
        sql += '\nWHERE ' + where
    sql += '\nORDER BY %s\nOFFSET %d ROWS FETCH NEXT %d ROWS ONLY;' % (
        order_by, (max(page, 1) - 1) * size, size)
    return sql


def sql_soft_delete_filter(alias=None):
    """统一逻辑删除过滤条件（本库 IsDeleted: 0=有效 1=已删除/失效）"""
    p = (alias + '.') if alias else ''
    return '%s%s = 0' % (p, qi('IsDeleted'))


# ---------------------------------------------------------------- DDL / 实体

TYPE_MAP = {
    'bigint': ('long', 'number', 'int', 'Long'),
    'int': ('int', 'number', 'int', 'Integer'),
    'smallint': ('short', 'number', 'int', 'Integer'),
    'tinyint': ('byte', 'number', 'int', 'Integer'),
    'bit': ('bool', 'boolean', 'bool', 'Boolean'),
    'decimal': ('decimal', 'number', 'float', 'BigDecimal'),
    'numeric': ('decimal', 'number', 'float', 'BigDecimal'),
    'money': ('decimal', 'number', 'float', 'BigDecimal'),
    'float': ('double', 'number', 'float', 'Double'),
    'real': ('float', 'number', 'float', 'Float'),
    'datetime': ('DateTime', 'string', 'datetime', 'Date'),
    'datetime2': ('DateTime', 'string', 'datetime', 'Date'),
    'date': ('DateTime', 'string', 'date', 'Date'),
    'time': ('TimeSpan', 'string', 'string', 'String'),
    'uniqueidentifier': ('Guid', 'string', 'string', 'String'),
}


def map_type(sqltype, lang='csharp'):
    i = {'csharp': 0, 'ts': 1, 'python': 2, 'java': 3}.get(lang, 0)
    t = (sqltype or 'nvarchar').lower()
    if t in TYPE_MAP:
        return TYPE_MAP[t][i]
    return {'csharp': 'string', 'ts': 'string', 'python': 'str', 'java': 'String'}[lang if lang in ('csharp', 'ts', 'python', 'java') else 'csharp']


def ddl(name):
    t = get(name)
    tn = short(t['table'])
    lines = []
    for c in t['columns']:
        s = '    %-28s %s' % (qi(c['name']), c['type'])
        if str(c['len']) == '-1' and (c['type'] or '').lower() in ('nvarchar', 'varchar', 'varbinary'):
            s += '(max)'
        elif c['len'] and c['type'].lower() not in ('text', 'ntext', 'image', 'xml') and c['len'] != '2147483647':
            if c['scale']:
                s += '(%s,%s)' % (c['len'], c['scale'])
            else:
                s += '(%s)' % c['len']
        if c['identity']:
            s += ' IDENTITY(1,1)'
        s += ' NOT NULL' if not c['nullable'] else ' NULL'
        lines.append(s)
    pks = [qi(c['name']) for c in t['columns'] if c['pk']]
    if pks:
        lines.append('    CONSTRAINT %s PRIMARY KEY CLUSTERED (%s)' % (qi('PK_' + tn), ', '.join(pks)))
    head = '-- %s  %s\nCREATE TABLE %s (\n' % (tn, t['comment'], qi(tn))
    return head + ',\n'.join(lines) + '\n);'


def entity(name, lang='csharp', namespace='FengMei.Mes'):
    t = get(name)
    tn = short(t['table'])
    cls = tn.replace('dbo.', '')
    cs = t['columns']
    if lang == 'csharp':
        out = ['using System;', '', 'namespace %s.Entities' % namespace, '{',
               '    /// <summary>%s</summary>' % t['comment'], '    public class %s' % cls, '    {']
        for c in cs:
            out.append('        /// <summary>%s</summary>' % c['comment'])
            out.append('        public %s %s { get; set; }' % (map_type(c['type'], 'csharp'), c['name']))
        out += ['    }', '}']
        return '\n'.join(out)
    if lang == 'ts':
        out = ['/** %s */' % t['comment'], 'export interface %s {' % cls]
        for c in cs:
            out.append('  /** %s */' % c['comment'])
            out.append('  %s%s: %s;' % (c['name'][0].lower() + c['name'][1:], '?', map_type(c['type'], 'ts')) if c['nullable']
                       else '  %s: %s;' % (c['name'][0].lower() + c['name'][1:], map_type(c['type'], 'ts')))
        out.append('}')
        return '\n'.join(out)
    if lang == 'python':
        out = ['from dataclasses import dataclass', 'from datetime import datetime', 'from decimal import Decimal', '',
               '', '@dataclass', 'class %s:' % cls, '    """%s"""' % t['comment']]
        for c in cs:
            py = map_type(c['type'], 'python')
            out.append('    %s: %s = None  # %s' % (c['name'], py, c['comment']))
        return '\n'.join(out)
    if lang == 'java':
        out = ['import java.math.BigDecimal;', 'import java.time.LocalDateTime;', '',
               '/** %s */' % t['comment'], 'public class %s {' % cls]
        for c in cs:
            out.append('    /** %s */' % c['comment'])
            out.append('    private %s %s;' % (map_type(c['type'], 'java'), c['name'][0].lower() + c['name'][1:]))
        out.append('}')
        return '\n'.join(out)
    raise SystemExit('不支持的语言：%s（可选 csharp/ts/python/java）' % lang)


# ---------------------------------------------------------------- 造数

SAMPLE_POOL = {
    'codeprefix': ['FM', 'SH', 'PK', 'MD', 'BT'],
    'station': ['OP10', 'OP20', 'OP30', 'OP40', 'OP50', 'EOL01'],
    'equip': ['EQ-001', 'EQ-002', 'EQ-003'],
    'material': ['MAT-1001', 'MAT-1002', 'MAT-1003'],
    'lot': ['L20261101-01', 'L20261101-02'],
    'op': ['E1001', 'E1002', 'E1003'],
}


def _pick(lst, i):
    return lst[i % len(lst)]


def mock_value(c, i, tn=''):
    n = c['name']
    ty = (c['type'] or '').lower()
    cap = int(c['len']) if str(c['len']).isdigit() and int(c['len']) < 4000 else 0
    low = n.lower()
    if 'batterypackcode' in low or low == 'packcode':
        return 'PK2611%06d' % (i + 1)
    if 'modulebarcode' in low:
        return 'MD2611%06d' % (i + 1)
    if 'cell_barcode' in low or low == 'barcode' or low.endswith('barcode'):
        return 'CL2611%08d' % (i + 1)
    if 'workorder' in low and 'code' in low or low == 'workorderno':
        return 'WO2611%05d' % (i + 1)
    if low.endswith('ordercode'):
        return 'WO2611%05d' % (i + 1)
    if 'stationcode' in low:
        return _pick(SAMPLE_POOL['station'], i)
    if 'equipmentcode' in low:
        return _pick(SAMPLE_POOL['equip'], i)
    if 'trolleycode' in low:
        return 'TR%04d' % (i + 1)
    if 'agvcode' in low:
        return 'AGV%02d' % (i % 5 + 1)
    if 'lotno' in low:
        return _pick(SAMPLE_POOL['lot'], i)
    if low.endswith('operatorcode') or low == 'operatecode' or low == 'import_by':
        return _pick(SAMPLE_POOL['op'], i)
    if 'processcode' in low or low == 'process':
        return 'P%02d' % (i % 8 + 10)
    if 'routecode' in low:
        return 'RT-PACK-A'
    if 'materialcode' in low or 'fm_material' in low:
        return _pick(SAMPLE_POOL['material'], i)
    if 'batterypacktype' in low or low in ('producttype', 'moduletype', 'batterytype', 'prodtype'):
        return 'PACK-590A'
    if low in ('isdeleted', 'isunbind', 'isdown', 'isenabled', 'enabled', 'active', 'isrunout'):
        return 0
    if 'result' in low:
        return _pick(['OK', 'OK', 'OK', 'NG'], i)
    if low == 'status' or low.endswith('status'):
        return 1
    if ty == 'bit':
        return 1 if i % 7 else 0
    if ty in ('int', 'smallint', 'tinyint', 'bigint'):
        return i + 1
    if ty in ('decimal', 'numeric', 'float', 'money', 'real'):
        return round(100 + (i * 7 % 50) / 3.0, 3)
    if ty in ('datetime', 'datetime2', 'date'):
        d = datetime(2026, 11, 1, 8, 0, 0)
        return d.strftime('%Y-%m-%d %H:%M:%S')
    v = '%s-%03d' % (n[:12], i + 1)
    return v[:cap] if cap else v


def mock_sql(name, n=10):
    t = get(name)
    tn = short(t['table'])
    cs = [c for c in t['columns'] if not c['identity'] and c['name'] != 'Id']
    rows = []
    for i in range(n):
        vals = []
        for c in cs:
            v = mock_value(c, i, tn)
            if isinstance(v, (int, float)):
                vals.append(str(v))
            else:
                vals.append("N'%s'" % str(v).replace("'", "''"))
        rows.append('(' + ', '.join(vals) + ')')
    return '-- %s 造数（仅供本地/测试库使用）\nINSERT INTO %s (%s)\nVALUES\n%s;' % (
        tn, qi(tn), ', '.join(qi(c['name']) for c in cs), ',\n'.join(rows))


# ---------------------------------------------------------------- 画像 / 报表

def profile(name):
    t = get(name)
    cs = t['columns']
    pk = [c['name'] for c in cs if c['pk']]
    return {
        'table': short(t['table']),
        'comment': t['comment'],
        'col_count': len(cs),
        'pk': pk,
        'nullable': sum(1 for c in cs if c['nullable']),
        'identity': [c['name'] for c in cs if c['identity']],
        'types': sorted({c['type'] for c in cs}),
        'business_key': business_key(t['table']),
        'long_text': [c['name'] for c in cs if (c['type'] or '').lower() in ('text', 'ntext', 'image', 'xml')],
        'time_cols': [c['name'] for c in cs if (c['type'] or '').lower() in ('datetime', 'datetime2', 'date')],
    }


def md_table(rows, header=None):
    if not rows:
        return '（空）'
    if isinstance(rows[0], dict):
        header = header or list(rows[0].keys())
        body = [[str(r.get(h, '')) for h in header] for r in rows]
    else:
        header = header or ['#'] + ['c%d' % i for i in range(1, len(rows[0]))]
        body = [[str(x) for x in r] for r in rows]
    out = ['| ' + ' | '.join(header) + ' |',
           '|' + '|'.join(['---'] * len(header)) + '|']
    for r in body:
        out.append('| ' + ' | '.join(x.replace('|', '\\|') for x in r) + ' |')
    return '\n'.join(out)


# ---------------------------------------------------------------- 统计分析

def _num(x):
    try:
        return float(str(x).strip())
    except Exception:
        return None


def read_csv(path, col):
    """读取 CSV 单列数值（容忍 BOM、千分位、空值）"""
    import csv
    vals = []
    with open(path, encoding='utf-8-sig', newline='') as f:
        rd = csv.DictReader(f)
        if col not in (rd.fieldnames or []):
            raise SystemExit('CSV 中没有列 %s，实际列：%s' % (col, rd.fieldnames))
        for r in rd:
            v = _num((r.get(col) or '').replace(',', ''))
            if v is not None:
                vals.append(v)
    return vals


def cpk(vals, lsl=None, usl=None, target=None):
    """过程能力：Cp/Cpk/Pp/Ppk + 直方图"""
    if len(vals) < 2:
        raise SystemExit('样本不足（至少 2 个数值）')
    mu = statistics.fmean(vals)
    sd = statistics.stdev(vals)          # 组内 sigma 近似
    psd = statistics.pstdev(vals)
    res = {
        'n': len(vals), 'mean': mu, 'stdev': sd, 'min': min(vals), 'max': max(vals),
        'target': target,
    }
    if lsl is not None and usl is not None:
        res['cp'] = (usl - lsl) / (6 * sd)
        res['cpk'] = min((usl - mu), (mu - lsl)) / (3 * sd)
        res['pp'] = (usl - lsl) / (6 * psd)
        res['ppk'] = min((usl - mu), (mu - lsl)) / (3 * psd)
        res['ooc'] = sum(1 for v in vals if v < lsl or v > usl)
        res['ooc_ppm'] = res['ooc'] / len(vals) * 1e6
    if target is not None:
        res['ca'] = (mu - target) / ((usl - lsl) / 2) if (lsl is not None and usl is not None) else None
    return res


def histogram(vals, bins=12, lsl=None, usl=None, width=46):
    lo, hi = min(vals), max(vals)
    if lsl is not None:
        lo = min(lo, lsl)
    if usl is not None:
        hi = max(hi, usl)
    if hi == lo:
        hi = lo + 1
    step = (hi - lo) / bins
    counts = [0] * bins
    for v in vals:
        k = int((v - lo) / step)
        counts[min(max(k, 0), bins - 1)] += 1
    mx = max(counts) or 1
    lines = []
    for i, c in enumerate(counts):
        a = lo + i * step
        flag = ''
        if lsl is not None and a < lsl:
            flag = ' <LSL'
        if usl is not None and a + step > usl:
            flag = ' >USL'
        lines.append('%9.3f |%-*s| %-4d%s' % (a, width, '#' * int(c / mx * width), c, flag))
    return '\n'.join(lines)


def ct_stats(seconds):
    """节拍统计：均值/中位/P95/最大"""
    s = sorted(seconds)
    n = len(s)
    p95 = s[min(int(0.95 * n), n - 1)]
    return {
        'n': n, 'mean': statistics.fmean(s), 'median': statistics.median(s),
        'p95': p95, 'max': s[-1], 'min': s[0],
        'total_h': sum(s) / 3600.0,
    }


def read_csv_rows(path):
    import csv
    with open(path, encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


# ---------------------------------------------------------------- 其它

def table_list(prefix=None, domain=None):
    out = []
    for t in tables():
        sn = short(t['table'])
        if prefix and not sn.startswith(prefix):
            continue
        if domain and not sn.startswith(domain):
            continue
        out.append(t)
    return out


def col_semantics(c):
    """把列注释拆成 枚举字典：'1:入站 2:出站' -> {'1':'入站','2':'出站'}"""
    txt = c.get('comment') or ''
    pairs = re.findall(r'(\d+)\s*[:：]\s*([^0-9;；,，]+)', txt)
    return {k: v.strip() for k, v in pairs}


# ---------------------------------------------------------------- 条码 43 倍率法

# 兜底字母表：0-9 -> 0-9，A-Z 去掉 I/O/Q -> 10 起（共 33 个）。真实 43 值映射以
# Pack_BatteryMagnificationRule 的 43 行数据为准，用 --rule-file 导入导出结果。
DEFAULT_MULT = {}
for _d in range(10):
    DEFAULT_MULT[str(_d)] = _d
for _i, _ch in enumerate('ABCDEFGHJKLMNPRSTUVWXYZ'):
    DEFAULT_MULT[_ch] = 10 + _i


def load_multiplier(path=None):
    """从 CSV（Character,DefinedValue）或字典读取 43 倍率表；缺省用兜底表"""
    if not path:
        return dict(DEFAULT_MULT)
    import csv
    m = {}
    with open(path, encoding='utf-8-sig', newline='') as f:
        for r in csv.DictReader(f):
            ch = (r.get('Character') or r.get('character') or '').strip()
            v = (r.get('DefinedValue') or r.get('definedvalue') or '').strip()
            if ch and v.lstrip('-').isdigit():
                m[ch.upper()] = int(v)
    return m or dict(DEFAULT_MULT)


def decode_multiplier(code, table=None):
    """逐字符映射 + 两种常见校验口径（简单和 / 加权和 mod 43）"""
    table = table or DEFAULT_MULT
    vals, unknown = [], []
    for i, ch in enumerate(code.upper()):
        v = table.get(ch)
        if v is None:
            unknown.append((i + 1, ch))
            vals.append(None)
        else:
            vals.append(v)
    known = [v for v in vals if v is not None]
    weighted = sum((i + 1) * v for i, v in enumerate(known))
    return {
        'values': vals,
        'sum': sum(known),
        'sum_mod43': sum(known) % 43,
        'weighted_sum': weighted,
        'weighted_mod43': weighted % 43,
        'unknown': unknown,
        'table_size': len(table),
    }


def _bootstrap():
    """供各技能脚本调用：确保能 import meslib 并返回模块自身"""
    return sys.modules[__name__]
