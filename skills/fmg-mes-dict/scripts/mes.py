# -*- coding: utf-8 -*-
"""
fmg-mes 技能族统一 CLI（纯标准库）。
所有子命令只依赖 data_dict.json，不需要数据库连接；输出可直接粘到 SSMS 执行。

用法示例：
  python mes.py search 追溯
  python mes.py table Pack_StationCrossInfo
  python mes.py cols Pack_TestEOL --no-audit
  python mes.py sql Pack_TestEOL --cols BatteryPackCode,TestResult --where "CreateTime >= '2026-10-01'" --top 100
  python mes.py ddl Pack_Template --full
  python mes.py entity Pack_BatteryPackInfo --lang ts
  python mes.py rel --table Pack_BatteryScrew
  python mes.py er --prefix Pack_Test
  python mes.py mock Pack_BatteryScrew -n 5
  python mes.py impact Pack_BatteryPackInfo
  python mes.py audit Pack_BatteryScrew
  python mes.py spc --csv out.csv --col Torque --lsl 30 --usl 40
  python mes.py oee --csv lifecycle.csv --station-col StationCode --ct-col CycleSeconds --result-col Result
  python mes.py barcode PK2611000123 --rule nameplate
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import meslib as M


def _p(s):
    print(s)


def cmd_search(a):
    tt, cc = M.search(a.kw)
    _p('## 命中表 %d 张' % len(tt))
    if tt:
        _p(M.md_table([{'表名': M.short(t['table']), '注释': t['comment'], '字段数': len(t['columns'])}
                       for t in tt]))
    _p('\n## 命中字段 %d 个（最多 60）' % len(cc))
    rows = [{'表': M.short(t['table']), '字段': c['name'], '类型': c['type'],
             '长度': c['len'], '可空': 'Y' if c['nullable'] else 'N', '说明': c['comment']}
            for t, c in cc[:60]]
    _p(M.md_table(rows))


def cmd_table(a):
    t = M.get(a.name)
    p = M.profile(t['table'])
    _p('### %s — %s' % (p['table'], p['comment']))
    _p('- 字段数 %s｜主键 %s｜业务键 %s｜自增 %s' % (p['col_count'], ','.join(p['pk']) or '无',
                                          p['business_key'] or '无', ','.join(p['identity']) or '无'))
    _p('- 时间列：%s' % (', '.join(p['time_cols']) or '无'))
    _p('- 大文本列：%s' % (', '.join(p['long_text']) or '无'))
    _p('')
    _p(M.md_table([{'列名': c['name'], '类型': c['type'], '长度': c['len'], '小数': c['scale'],
                    '主键': 'PK' if c['pk'] else '', '自增': 'ID' if c['identity'] else '',
                    '可空': 'Y' if c['nullable'] else 'N', '默认': c['default'], '说明': c['comment']}
                   for c in t['columns']]))


def cmd_cols(a):
    cs = M.cols(a.name, with_audit=not a.no_audit)
    _p(' '.join(c['name'] for c in cs))


def cmd_tables(a):
    ts = M.table_list(prefix=a.prefix)
    _p(M.md_table([{'表名': M.short(t['table']), '字段数': len(t['columns']), '注释': t['comment']} for t in ts]))
    _p('\n共 %d 张表' % len(ts))


def cmd_sql(a):
    cs = a.cols.split(',') if a.cols else None
    _p(M.sql_select(a.table, columns=cs, where=a.where, order=a.order, top=a.top))


def cmd_paged(a):
    _p(M.sql_paged(a.table, a.order, page=a.page, size=a.size, where=a.where))


def cmd_ddl(a):
    _p(M.ddl(a.name))


def cmd_entity(a):
    _p(M.entity(a.name, lang=a.lang))


def cmd_mock(a):
    _p(M.mock_sql(a.name, n=a.n))


def cmd_rel(a):
    rels = M.relations(prefix=a.prefix)
    if a.table:
        tn = M.short(M.get(a.table)['table'])
        rels = [r for r in rels if r[0] == tn or r[2] == tn]
    _p('| 子表（事实/明细） | 关联列 | 父表（主数据） | 置信度 |')
    _p('|---|---|---|---|')
    for r in rels:
        _p('| %s | %s | %s | %s |' % r)
    _p('\n共 %d 条关系（基于同名业务列推断，非数据库外键）' % len(rels))


def cmd_er(a):
    rels = M.relations(prefix=a.prefix)
    keep = set()
    for c, col, p, _ in rels:
        keep.add(c)
        keep.add(p)
    _p('```mermaid')
    _p('erDiagram')
    for c, col, p, _ in rels:
        _p('  %s ||--o{ %s : "%s"' % (p.replace('.', '_'), c.replace('.', '_'), col))
    _p('```')


def cmd_impact(a):
    tn = M.short(M.get(a.name)['table'])
    rels = M.relations()
    down = [r for r in rels if r[2] == tn]
    up = [r for r in rels if r[0] == tn]
    p = M.profile(tn)
    _p('### 变更影响分析：%s（%s）' % (tn, p['comment']))
    _p('- 字段数 %s，其中可空 %s 个、大文本 %s 个' % (p['col_count'], p['nullable'], len(p['long_text'])))
    _p('\n**下游引用本表的表（改字段会波及）**：%d 张' % len(down))
    if down:
        _p(M.md_table([{'表': r[0], '关联列': r[1], '风险': '高' if r[1] in ('BatteryPackCode', 'ModuleBarcode', 'WorkOrderCode') else '中'}
                       for r in down]))
    _p('\n**本表引用的主数据表**：%d 张' % len(up))
    if up:
        _p(M.md_table([{'表': r[2], '关联列': r[1]} for r in up]))
    _p('\n**改表前必查**：')
    _p('1. 该列是否为业务唯一键（%s），是否有历史数据需要回填' % (p['business_key'] or '无'))
    _p('2. 是否有 LOG_*/Print_* 表把该字段冻结进 JSON（改结构不影响 JSON，但解析代码要同步）')
    _p('3. 是否有上位机（PLC 接口）按列名直写，改名即断链')


def cmd_audit(a):
    t = M.get(a.name)
    tn = M.short(t['table'])
    cs = M.cols(tn)
    keys = [c for c in cs if c['name'].endswith('Code') or c['name'].endswith('Barcode')]
    times = [c['name'] for c in cs if (c['type'] or '').lower() in ('datetime', 'datetime2')]
    _p('-- ===== 数据质量稽核：%s（%s） =====' % (tn, t['comment']))
    _p('-- 1) 空值密度：找出实际大量为空的“伪必填”列')
    sel = ',\n       '.join("SUM(CASE WHEN [%s] IS NULL THEN 1 ELSE 0 END) AS [%s_null]" % (c['name'], c['name'])
                           for c in cs if c['nullable'] and (c['type'] or '').lower() not in ('text', 'ntext'))
    _p('SELECT COUNT(*) AS total,\n       %s\nFROM [%s];\n' % (sel, tn))
    _p('-- 2) 业务键重复：同一业务键多条记录，通常是重推/重发导致')
    if keys:
        k = keys[0]['name']
        _p("SELECT [%s], COUNT(*) AS cnt\nFROM [%s]\nWHERE [IsDeleted] = 0\nGROUP BY [%s]\nHAVING COUNT(*) > 1\nORDER BY cnt DESC;\n" % (k, tn, k))
    _p('-- 3) 时序倒挂：结束时间早于开始时间，或创建时间晚于业务时间')
    if len(times) >= 2:
        _p("SELECT *\nFROM [%s]\nWHERE [%s] < [%s];\n" % (tn, times[1], times[0]))
    _p('-- 4) 逻辑删除残留：IsDeleted=1 但被下游表正常引用')
    _p("SELECT COUNT(*) AS deleted_rows FROM [%s] WHERE [IsDeleted] = 1;" % tn)


def cmd_spc(a):
    vals = M.read_csv(a.csv, a.col)
    r = M.cpk(vals, lsl=a.lsl, usl=a.usl, target=a.target)
    _p('## 过程能力（%s / %s）' % (os.path.basename(a.csv), a.col))
    for k in ('n', 'mean', 'stdev', 'min', 'max'):
        _p('- %-6s %s' % (k, round(r[k], 4)))
    if 'cpk' in r:
        _p('- Cp %s / Cpk %s' % (round(r['cp'], 3), round(r['cpk'], 3)))
        _p('- Pp %s / Ppk %s' % (round(r['pp'], 3), round(r['ppk'], 3)))
        _p('- 超差 %s 件（%s ppm）' % (r['ooc'], round(r['ooc_ppm'])))
        verdict = '优秀(≥1.67)' if r['cpk'] >= 1.67 else '合格(≥1.33)' if r['cpk'] >= 1.33 else \
                  '临界(1.0~1.33)' if r['cpk'] >= 1.0 else '不足(<1.0)'
        _p('- 判定：%s' % verdict)
    _p('\n```')
    _p(M.histogram(vals, lsl=a.lsl, usl=a.usl))
    _p('```')


def cmd_oee(a):
    rows = M.read_csv_rows(a.csv)
    if not rows:
        raise SystemExit('CSV 为空')
    by = {}
    for r in rows:
        st = r.get(a.station_col) or 'ALL'
        by.setdefault(st, []).append(r)
    out = []
    for st, rs in by.items():
        cts = [float(r[a.ct_col]) for r in rs if r.get(a.ct_col) not in (None, '')]
        ng = sum(1 for r in rs if (r.get(a.result_col) or '').upper() in ('NG', '2', 'FALSE'))
        s = M.ct_stats(cts) if cts else {'mean': 0, 'median': 0, 'p95': 0, 'max': 0, 'n': 0, 'total_h': 0}
        out.append({'工站': st, '记录数': len(rs), 'NG数': ng,
                    'NG率%': round(ng / len(rs) * 100, 2) if rs else 0,
                    '平均CT(s)': round(s['mean'], 2), '中位CT': round(s['median'], 2),
                    'P95 CT': round(s['p95'], 2), '最大CT': round(s['max'], 2),
                    '累计工时(h)': round(s['total_h'], 2)})
    out.sort(key=lambda x: -x['平均CT(s)'])
    _p('## 工站节拍与直通率（按平均 CT 降序，首行即瓶颈候选）')
    _p(M.md_table(out))
    _p('\n> 口径：CT 取工序生命周期 CycleSeconds；NG 取 Result 为 NG/2/false；瓶颈需结合工站并联数量与班次折算。')


def cmd_barcode(a):
    code = a.code.strip()
    _p('## 条码解析：%s' % code)
    _p('- 总长 %d 位' % len(code))
    _p('- 逐位：' + ' '.join('%d:%s' % (i, ch) for i, ch in enumerate(code, 1)))
    tbl = M.load_multiplier(getattr(a, 'rule_file', None))
    r = M.decode_multiplier(code, tbl)
    _p('- 43倍率映射值：%s' % ' '.join('?' if v is None else str(v) for v in r['values']))
    _p('- 映射值之和 %d（mod43=%d）｜位权加权和 %d（mod43=%d）'
       % (r['sum'], r['sum_mod43'], r['weighted_sum'], r['weighted_mod43']))
    if r['unknown']:
        _p('- **映射表缺字符**：%s（用 --rule-file 导入 Pack_BatteryMagnificationRule 导出结果）'
           % ', '.join('第%d位 %s' % u for u in r['unknown']))
    _p('- 映射表规模：%d 个字符%s' % (r['table_size'], '（兜底表，非客户正式表）' if not getattr(a, 'rule_file', None) else ''))
    _p('- 日期候选：%s' % (', '.join(_date_candidates(code)) or '未识别'))
    if a.rule == 'nameplate':
        _p('\n> 铭牌分段见 Pack_BatteryNameplateRule（PackCodePrefix/VWCode/PartCode/DunsCode/BGRCode/SupplierCode/'
           'ProjectCode + 分隔符），按 BatteryType 取 IsEnabled=1 且 RuleVersion 最新的记录。')
    _p('\n```sql')
    _p("-- 1) 取 43 倍率表（导出成 CSV 后加 --rule-file 复用）")
    _p("SELECT [Character], [DefinedValue] FROM [Pack_BatteryMagnificationRule] ORDER BY [DefinedValue];")
    _p("-- 2) 反查条码归属")
    _p("SELECT * FROM [Pack_BatteryPackInfo] WHERE [BatteryPackCode] = N'%s';" % code)
    _p("SELECT * FROM [Pack_BatteryNameplateRule] WHERE [IsEnabled] = 1 ORDER BY [RuleVersion] DESC;")
    _p('```')


def _date_candidates(code):
    import re
    out = []
    for m in re.finditer(r'(20\d{2})(\d{2})(\d{2})', code):
        y, mo, d = m.groups()
        if 1 <= int(mo) <= 12 and 1 <= int(d) <= 31:
            out.append('%s-%s-%s' % (y, mo, d))
    for m in re.finditer(r'(?<!\d)(\d{2})(\d{2})(\d{2})(?!\d)', code):
        y, mo, d = m.groups()
        if 1 <= int(mo) <= 12 and 1 <= int(d) <= 31:
            out.append('20%s-%s-%s(两位年)' % (y, mo, d))
    return out


def cmd_stats(a):
    ts = M.tables()
    total = sum(len(t['columns']) for t in ts)
    _p('| 域 | 表数 | 字段数 |')
    _p('|---|---|---|')
    groups = {}
    for t in ts:
        sn = M.short(t['table'])
        g = sn.split('_')[0]
        groups.setdefault(g, [0, 0])
        groups[g][0] += 1
        groups[g][1] += len(t['columns'])
    for g, (n, c) in sorted(groups.items(), key=lambda x: -x[1][1]):
        _p('| %s | %d | %d |' % (g, n, c))
    _p('| **合计** | **%d** | **%d** |' % (len(ts), total))


SKILL = "fmg-mes-dict"

INCIDENTS = [
    ("搜不到表 / 字段",
     "`search 关键词` 无结果", "提示",
     "换同义词再搜，或用 `tables --prefix` 按前缀浏览；确实没有就登记字典需求", "数据管理员", "记入周报"),
    ("生成的 SQL 列名在库里不存在",
     "`cols` / `sql` 给出的列执行时报「无效的列名」", "重要",
     "多为字典与生产库版本不一致：重新导出 data_dict.json 后重跑", "IT", "24 小时内"),
    ("字典版本落后于实际库结构",
     "新加的列在字典里查不到", "重要",
     "重新生成字典（含 sha256），并同步 `dict/` 下所有 json", "IT + 数据管理员", "24 小时内"),
    ("`mock` 造数失败（NOT NULL / 外键）",
     "生成的 INSERT 执行报约束错误", "提示",
     "按报错指定必填列或先造主档，再重试", "开发", "记入周报"),
]


def _triage(argv):
    """异常处置：懒加载 skillkit（保持脚本顶层只依赖标准库）。"""
    shared = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "_shared")
    if shared not in sys.path:
        sys.path.insert(0, shared)
    import skillkit as K
    kw = None
    for i, v in enumerate(argv):
        if v == "--issue" and i + 1 < len(argv):
            kw = argv[i + 1]
        elif v.startswith("--issue="):
            kw = v.split("=", 1)[1]
    K.triage(INCIDENTS, skill=SKILL, issue=kw)
    return 0


def main():
    if len(sys.argv) == 1:
        tables = M.tables()
        columns = sum(len(item.get('columns') or []) for item in tables)
        print('# fmg-mes-dict · 可执行脚本')
        print()
        print('## 能力')
        print('按字典检索表/字段、生成 SELECT/DDL/实体/造数/关系图，并做离线 SPC/OEE/条码分析；不连数据库。')
        print()
        print('## 子命令')
        print('`search` / `table` / `cols` / `tables` / `stats` / `sql` / `paged` / `ddl` / `entity` / `mock` / `rel` / `er` / `impact` / `audit` / `spc` / `oee` / `barcode` / `triage`')
        print()
        print(f'字典：{len(tables)} 表 / {columns} 字段')
        return
    ap = argparse.ArgumentParser(description='fmg-mes 数据字典 CLI')
    sub = ap.add_subparsers(dest='cmd', required=True)

    s = sub.add_parser('search', help='按关键词搜表/字段'); s.add_argument('kw'); s.set_defaults(f=cmd_search)
    s = sub.add_parser('table', help='看单表完整结构'); s.add_argument('name'); s.set_defaults(f=cmd_table)
    s = sub.add_parser('cols', help='只列字段名（便于拼 SQL）'); s.add_argument('name')
    s.add_argument('--no-audit', action='store_true'); s.set_defaults(f=cmd_cols)
    s = sub.add_parser('tables', help='按前缀列表'); s.add_argument('--prefix'); s.set_defaults(f=cmd_tables)
    s = sub.add_parser('stats', help='各域表数/字段数'); s.set_defaults(f=cmd_stats)

    s = sub.add_parser('sql', help='生成 SELECT')
    s.add_argument('table'); s.add_argument('--cols'); s.add_argument('--where')
    s.add_argument('--order'); s.add_argument('--top', type=int); s.set_defaults(f=cmd_sql)

    s = sub.add_parser('paged', help='生成分页 SELECT')
    s.add_argument('table'); s.add_argument('--order', required=True)
    s.add_argument('--page', type=int, default=1); s.add_argument('--size', type=int, default=50)
    s.add_argument('--where'); s.set_defaults(f=cmd_paged)

    s = sub.add_parser('ddl', help='生成建表语句'); s.add_argument('name')
    s.add_argument('--full', action='store_true'); s.set_defaults(f=cmd_ddl)

    s = sub.add_parser('entity', help='生成实体类'); s.add_argument('name')
    s.add_argument('--lang', default='csharp', choices=['csharp', 'ts', 'python', 'java']); s.set_defaults(f=cmd_entity)

    s = sub.add_parser('mock', help='生成造数 INSERT'); s.add_argument('name')
    s.add_argument('-n', type=int, default=10); s.set_defaults(f=cmd_mock)

    s = sub.add_parser('rel', help='表关系推断'); s.add_argument('--table'); s.add_argument('--prefix'); s.set_defaults(f=cmd_rel)
    s = sub.add_parser('er', help='Mermaid ER 图'); s.add_argument('--prefix'); s.set_defaults(f=cmd_er)
    s = sub.add_parser('impact', help='结构变更影响面'); s.add_argument('name'); s.set_defaults(f=cmd_impact)
    s = sub.add_parser('audit', help='数据质量稽核 SQL'); s.add_argument('name'); s.set_defaults(f=cmd_audit)

    s = sub.add_parser('spc', help='CPK/直方图（离线 CSV）')
    s.add_argument('--csv', required=True); s.add_argument('--col', required=True)
    s.add_argument('--lsl', type=float); s.add_argument('--usl', type=float)
    s.add_argument('--target', type=float); s.set_defaults(f=cmd_spc)

    s = sub.add_parser('oee', help='工站节拍/直通率（离线 CSV）')
    s.add_argument('--csv', required=True); s.add_argument('--station-col', default='StationCode')
    s.add_argument('--ct-col', default='CycleSeconds'); s.add_argument('--result-col', default='Result')
    s.set_defaults(f=cmd_oee)

    s = sub.add_parser('barcode', help='条码解析'); s.add_argument('code')
    s.add_argument('--rule', default='auto', choices=['auto', 'nameplate'])
    s.add_argument('--rule-file', help='43倍率表 CSV（Character,DefinedValue）')
    s.set_defaults(f=cmd_barcode)

    s = sub.add_parser('triage', help='数据异常怎么处置（判定/级别/责任人/时限）')
    s.add_argument('--issue', help='只看某条异常（支持关键词匹配）')
    s.set_defaults(f=lambda a: _triage([] if not a.issue else ['--issue', a.issue]))

    a = ap.parse_args()
    a.f(a)


if __name__ == '__main__':
    main()
