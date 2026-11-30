# -*- coding: utf-8 -*-
"""SQL 静态审查：针对本库（SQL Server + IsDeleted 软删除 + 大表事实表）的规则集"""
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import meslib as M
except ImportError:
    # 从仓库根目录任意深度运行时，向上找 skills/fmg-mes-dict/scripts。
    _d = os.path.dirname(os.path.abspath(__file__))
    _found = None
    while True:
        _p = os.path.join(_d, 'skills', 'fmg-mes-dict', 'scripts')
        if os.path.isdir(_p):
            _found = _p
            break
        _parent = os.path.dirname(_d)
        if _parent == _d:
            break
        _d = _parent
    if _found:
        sys.path.insert(0, _found)
    import meslib as M

LOG_TABLES = {'LOG_OperationLog', 'LOG_ProcessReportPushLog', 'LOG_StationCrossPushLog',
              'LOG_TransportRequestPushLog', 'LOG_WorkOrderReceiveLog', 'Module_MesCellFetchLog',
              'Module_MesUploadLog', 'mes_upload_log_mes_log', 'Module_TransitRecord',
              'Module_ProcessDataCollection'}


def known_tables():
    return {M.short(t['table']) for t in M.tables()}


def has_col(t, c):
    try:
        return any(x['name'].lower() == c.lower() for x in M.cols(t))
    except SystemExit:
        return False


def review(sql):
    issues = []
    lines = sql.split('\n')
    tb = known_tables()
    used = set(re.findall(r'\[?([A-Za-z_][A-Za-z0-9_]*)\]?', sql))
    tables = [x for x in used if x in tb]

    def add(level, rule, line, msg, fix):
        issues.append({'级别': level, '规则': rule, '行': line, '问题': msg, '建议': fix})

    for i, ln in enumerate(lines, 1):
        u = ln.upper()
        if re.search(r'\bSELECT\s+\*', u) and 'TOP' not in u and 'EXISTS' not in u:
            add('中', 'SELECT *', i, '取全列，大表（TestDetail/Print_Job）会拖垮 IO', '显式列名，至少排除 text/ntext 列')
        if re.search(r'\bFROM\s+\[?\w+\]?\s*,\s*\[?\w+', ln):
            add('高', '隐式连接', i, 'FROM a, b 形式的笛卡尔风险，漏写 WHERE 会爆行数', '改 INNER JOIN ... ON')
        if re.search(r"LIKE\s+'%", ln, re.I):
            add('中', '前置通配 LIKE', i, "LIKE '%x' 无法走索引", '改后缀匹配，或改用全文索引/倒排')
        if re.search(r'ISNULL\s*\(\s*\[?\w+\]?\s*,', u) and ('WHERE' in u or 'JOIN' in u):
            add('中', '索引列套函数', i, 'WHERE/JOIN 里对列套 ISNULL 会导致索引失效', '改写为 (col = @v OR (col IS NULL AND @v IS NULL))')
        if re.search(r"CONVERT\s*\(\s*VARCHAR.*\)\s*=\s*'", u):
            add('中', '索引列套函数', i, 'CONVERT(col) = 常量，无法用索引', '把转换放到参数侧，或用范围查询')
        if re.search(r"\bNOT\s+IN\s*\(", u):
            add('中', 'NOT IN 空值陷阱', i, '子查询含 NULL 时 NOT IN 返回空集', '改 NOT EXISTS')

    # 表级规则
    for t in tables:
        body = sql
        if t in LOG_TABLES:
            if re.search(r'\[%s\][^;]*?\bIsDeleted\b' % t, body, re.S | re.I):
                add('高', '日志表无 IsDeleted', '-', '%s 是事件流水表，没有 IsDeleted 列，加了会报错' % t, '删掉该条件')
        else:
            if has_col(t, 'IsDeleted') and not re.search(r'IsDeleted', body, re.I):
                add('高', '漏软删除过滤', '-', '%s 有 IsDeleted，未过滤会把已删除/已作废记录算进结果' % t, '加 [IsDeleted] = 0')
        if has_col(t, 'EndTime') and not re.search(r'\b(StartTime|EndTime|CreateTime|FinishTime|Calc_time)\b', body, re.I):
            add('中', '缺时间范围', '-', '%s 是事实表，无时间条件会全表扫' % t, '加 StartTime >= @from AND < @to')
        if t == 'Pack_RouteProcessLifeCycle' and re.search(r'AVG\s*\(\s*CycleSeconds', body, re.I) \
                and not re.search(r'StepLevel', body, re.I):
            add('中', '口径错误', '-', '生命周期表混算父子工步，AVG(CycleSeconds) 会失真', '加 AND StepLevel = 0')
        if t == 'Pack_BatteryScrew' and re.search(r'AVG\s*\(\s*Torque', body, re.I) \
                and not re.search(r'ScrewBoltNo', body, re.I):
            add('中', '口径错误', '-', '多螺栓混算扭矩，组间差异会掩盖真实波动', '按 ScrewBoltNo / EquipmentCode 分组')
        if re.search(r"\[?TestResult\]?\s*=\s*'ok'", body, re.I) \
                and not re.search(r'UPPER\s*\(\s*\[?TestResult', body, re.I):
            add('中', '大小写不一致', '-', "TestResult 实际有 'ok'/'OK' 混写", "用 UPPER([TestResult]) = 'OK'")

    # 中文字符串缺 N 前缀
    for i, ln in enumerate(lines, 1):
        for m in re.finditer(r"(?<![Nn])'([^']*[\u4e00-\u9fff][^']*)'", ln):
            add('中', '缺 N 前缀', i, '中文字面量未加 N，非 Unicode 排序规则下会丢字', "改 N'%s'" % m.group(1)[:20])

    # 事务与更新
    if re.search(r'\bUPDATE\b|\bDELETE\b', sql, re.I):
        if not re.search(r'\bWHERE\b', sql, re.I):
            add('高', '无条件更新', '-', '无 WHERE 的 UPDATE/DELETE 会改全表', '先 SELECT 验证条件，再执行')
        if re.search(r'\bDELETE\b', sql, re.I):
            add('中', '物理删除', '-', '本库约定软删除，物理删除会断追溯链', '改 UPDATE ... SET IsDeleted = 1')
    return issues


SKILL = "fmg-mes-sql-review"

INCIDENTS = [
    ("审查通过但执行报错",
     "静态审查无命中，实际执行失败", "重要",
     "静态审查覆盖不到语义与执行计划：拿实际执行计划再看，别把「通过」当「正确」", "开发", "24 小时内"),
    ("读取文件编码错误",
     "报 UnicodeDecodeError", "提示",
     "文件另存为 UTF-8；脚本已用 utf-8-sig 兼容 BOM", "开发", "当场处理"),
    ("从 stdin 读不到内容",
     "审查输出「未发现规则命中项」但明显有问题", "提示",
     "确认管道是否真的传入了 SQL，或改用 `文件路径` 参数", "开发", "当场处理"),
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
    if len(sys.argv) > 1 and sys.argv[1] == 'triage':
        _triage(sys.argv[2:])
        return
    ap = argparse.ArgumentParser(description='SQL 静态审查（面向峰梅 MES 库）')
    ap.add_argument('file', nargs='?', help='SQL 文件；省略则从 stdin 读')
    a = ap.parse_args()
    sql = open(a.file, encoding='utf-8-sig').read() if a.file else sys.stdin.read()
    issues = review(sql)
    if not issues:
        print('未发现规则命中项。注意：静态审查覆盖不到语义错误与执行计划问题，仍需看实际执行计划。')
        return
    order = {'高': 0, '中': 1, '低': 2}
    issues.sort(key=lambda x: order.get(x['级别'], 3))
    print(M.md_table(issues))
    hi = sum(1 for x in issues if x['级别'] == '高')
    print('\n共 %d 项，其中高 %d 项。' % (len(issues), hi))


if __name__ == '__main__':
    main()
