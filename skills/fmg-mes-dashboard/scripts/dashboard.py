# -*- coding: utf-8 -*-
"""生产看板需求包：输出自带样式的 HTML（KPI 卡片 + 可复制的取数 SQL）"""
import argparse
import html
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

KPI = {
    'quality': dict(title='质量看板', desc='下线直通率与 NG 分布',
                    cards=[
                        ('当日下线包数', 'Pack_BatteryPackInfo', 'PackStatus = 1 且 EndTime 落在当日', 'pack'),
                        ('EOL 直通率', 'Pack_TestEOL', "UPPER(TestResult) = 'OK' / 总测试次数", 'rate'),
                        ('气密直通率', 'Pack_TestBoxAir', "同上；首检单独统计", 'rate'),
                        ('返修包数', 'Pack_BatteryPackInfo', 'PackStatus = 3（返修上线）或 RepairTime 非空', 'count'),
                        ('NG 工站 TOP3', 'Pack_TestEOL 等 7 表 UNION', '按 StationCode 分组的 NG 计数', 'rank'),
                        ('复测率', 'Pack_TestEOL', '同包 attempts > 1 的占比', 'rate')],
                    sql='''-- 当日直通率（7 张测试表汇总）
WITH t AS (
    SELECT 'EOL' AS N, BatteryPackCode, StationCode, TestResult, StartTime, ReworkStatus FROM Pack_TestEOL WHERE IsDeleted = 0
    UNION ALL SELECT 'AIR', BatteryPackCode, StationCode, TestResult, StartTime, ReworkStatus FROM Pack_TestBoxAir WHERE IsDeleted = 0
    UNION ALL SELECT 'DCR', BatteryPackCode, StationCode, TestResult, StartTime, ReworkStatus FROM Pack_TestDCR WHERE IsDeleted = 0
)
SELECT N, COUNT(*) AS 次数,
       SUM(CASE WHEN UPPER(TestResult) = 'OK' THEN 1 ELSE 0 END) AS OK次数,
       CAST(100.0 * SUM(CASE WHEN UPPER(TestResult) = 'OK' THEN 1 ELSE 0 END) / COUNT(*) AS decimal(5,2)) AS 直通率
FROM t
WHERE StartTime >= CAST(GETDATE() AS date) AND StartTime < DATEADD(DAY, 1, CAST(GETDATE() AS date))
GROUP BY N;'''),
    'oee': dict(title='产能看板', desc='节拍、产出与瓶颈',
                cards=[
                    ('当日下线包数', 'Pack_BatteryPackInfo', 'EndTime 当日且 PackStatus=1', 'count'),
                    ('实际 UPH', 'Pack_BatteryPackInfo', '下线数 / 首末包时间跨度', 'rate'),
                    ('瓶颈工站', 'Pack_RouteProcessLifeCycle', 'AVG(CycleSeconds) 最大且 StepLevel=0', 'rank'),
                    ('平均在制时长', 'Pack_BatteryPackInfo', 'EndTime - StartTime 均值', 'time'),
                    ('悬空工步数', 'Pack_RouteProcessLifeCycle', 'Status=1 且 StartTime 早于 4 小时前', 'count')],
                sql='''-- 每 2 小时产出与节拍
SELECT DATEADD(HOUR, DATEDIFF(HOUR, 0, EndTime) / 2 * 2, 0) AS 时段,
       COUNT(*) AS 下线包数,
       AVG(DATEDIFF(MINUTE, StartTime, EndTime)) AS 平均在制分钟
FROM Pack_BatteryPackInfo
WHERE PackStatus = 1 AND EndTime >= CAST(GETDATE() AS date) AND EndTime < DATEADD(DAY, 1, CAST(GETDATE() AS date))
  AND IsDeleted = 0
GROUP BY DATEADD(HOUR, DATEDIFF(HOUR, 0, EndTime) / 2 * 2, 0)
ORDER BY 时段;'''),
    'integration': dict(title='接口健康度看板', desc='厂级 MES / ERP / BH 上报成功率',
                        cards=[
                            ('报工推送成功率', 'LOG_ProcessReportPushLog', 'PushStatus 成功数 / 总数', 'rate'),
                            ('工单接收成功率', 'LOG_WorkOrderReceiveLog', 'HandleStatus 成功数 / 总数', 'rate'),
                            ('进出站推送成功率', 'LOG_StationCrossPushLog', 'PushStatus 成功数 / 总数', 'rate'),
                            ('BH 追溯上报成功率', 'Factory_BhTraceLog', 'IsSuccess = 1 占比', 'rate'),
                            ('积压未成功条数', '各 LOG 表', 'PushStatus 非成功且 RetryCount < 上限', 'count')],
                        sql='''-- 各接口近 24h 成功率
SELECT '报工' AS 接口, COUNT(*) AS 总数,
       SUM(CASE WHEN PushStatus = 1 THEN 1 ELSE 0 END) AS 成功,
       CAST(100.0 * SUM(CASE WHEN PushStatus = 1 THEN 1 ELSE 0 END) / COUNT(*) AS decimal(5,2)) AS 成功率
FROM LOG_ProcessReportPushLog WHERE FirstPushTime >= DATEADD(HOUR, -24, GETDATE())
UNION ALL
SELECT '工单接收', COUNT(*), SUM(CASE WHEN HandleStatus = 1 THEN 1 ELSE 0 END),
       CAST(100.0 * SUM(CASE WHEN HandleStatus = 1 THEN 1 ELSE 0 END) / COUNT(*) AS decimal(5,2))
FROM LOG_WorkOrderReceiveLog WHERE CreateTime >= DATEADD(HOUR, -24, GETDATE());'''),
    'trace': dict(title='追溯看板', desc='在制、卡点与追溯完整率',
                  cards=[
                      ('在制包数', 'Pack_BatteryPackInfo', 'PackStatus = 0', 'count'),
                      ('卡在某工站超 1h', 'Pack_StationCrossInfo', 'InBoundTime 有值、OutBoundTime 为空', 'count'),
                      ('无生命周期记录的包', 'Pack_RouteProcessLifeCycle', '左连接为空', 'count'),
                      ('物料批次缺失率', 'Pack_BatteryMaterial', 'LotNo 为空占比', 'rate')],
                  sql='''-- 卡在工站超 1 小时
SELECT BatteryPackCode, StationCode, InBoundTime,
       DATEDIFF(MINUTE, InBoundTime, GETDATE()) AS 滞留分钟
FROM Pack_StationCrossInfo
WHERE Type = 1 AND OutBoundTime IS NULL AND IsDeleted = 0
  AND InBoundTime < DATEADD(HOUR, -1, GETDATE())
ORDER BY 滞留分钟 DESC;'''),
    'print': dict(title='标签打印看板', desc='打印任务成功率与失败原因',
                  cards=[
                      ('当日打印任务数', 'Print_Job', 'created_at 当日', 'count'),
                      ('打印失败数', 'Print_JobReceipt', "status 为失败的 receipt 数", 'count'),
                      ('打印机可用数', 'Print_Printer', 'enabled = 1 AND available = 1', 'count'),
                      ('模板发布数', 'Print_TemplateVersion', 'published_at 当日', 'count')],
                  sql='''-- 打印失败原因 TOP10（近 7 天）
SELECT r.error_code, r.error_message, COUNT(*) AS 次数
FROM Print_JobReceipt r
WHERE r.status <> 1 AND r.occurred_at >= DATEADD(DAY, -7, GETDATE())
GROUP BY r.error_code, r.error_message
ORDER BY 次数 DESC;'''),
}

TMPL = '''<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>{title} · 峰梅 MES</title>
<style>
:root{{--bg:#f5f7fa;--card:#fff;--line:#e3e8ef;--ink:#1f2937;--sub:#6b7280;--brand:#1d4ed8;--warn:#b45309;--ok:#047857;}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--ink);font:14px/1.6 "Microsoft YaHei UI","Microsoft YaHei",system-ui,sans-serif}}
header{{padding:22px 32px;background:var(--card);border-bottom:1px solid var(--line)}}
h1{{margin:0;font-size:20px;font-weight:600}}
header p{{margin:4px 0 0;color:var(--sub);font-size:13px}}
main{{padding:24px 32px;max-width:1240px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:14px;margin-bottom:26px}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px}}
.card .k{{font-size:13px;color:var(--sub)}}
.card .v{{font-size:15px;font-weight:600;margin-top:6px;color:var(--brand)}}
.card .src{{font-size:12px;color:var(--sub);margin-top:8px;font-family:Consolas,monospace}}
h2{{font-size:15px;margin:0 0 10px}}
pre{{background:#0f172a;color:#e2e8f0;padding:16px;border-radius:10px;overflow:auto;font:12.5px/1.7 Consolas,"Cascadia Code",monospace}}
.note{{background:#fffbeb;border-left:3px solid var(--warn);padding:10px 14px;border-radius:6px;font-size:13px;color:#7c2d12}}
</style></head><body>
<header><h1>{title}</h1><p>{desc}｜数据源：HSMES_FengMei_SH_MP（153 表 / 2862 字段）｜生成时间 {ts}</p></header>
<main>
<div class="grid">{cards}</div>
<h2>取数 SQL（在 SSMS 执行后回填上方指标）</h2>
<pre>{sql}</pre>
<div class="note">看板口径提醒：截图前确认时间范围与 <code>IsDeleted = 0</code> 条件；测试结果判定统一用 <code>UPPER(TestResult) = 'OK'</code>；节拍统计需限定 <code>StepLevel = 0</code>。</div>
</main></body></html>'''


def build(domain):
    d = KPI[domain]
    from datetime import datetime
    cards = ''.join(
        '<div class="card"><div class="k">%s</div><div class="v">待取数</div>'
        '<div class="src">%s</div><div class="src">%s</div></div>' % (
            html.escape(k), html.escape(t), html.escape(c))
        for k, t, c, _ in d['cards'])
    return TMPL.format(title=html.escape(d['title']), desc=html.escape(d['desc']),
                       cards=cards, sql=html.escape(d['sql']),
                       ts=datetime.now().strftime('%Y-%m-%d %H:%M'))


SKILL = "fmg-mes-dashboard"

INCIDENTS = [
    ("卡片数字与现场对不上",
     "同一指标和现场报表差 3% 以上", "重要",
     "1) 先在页面上核对口径与时间窗；2) 确认是否含返修/复测；3) 结论里写清口径", "数据管理员", "24 小时内"),
    ("需求包生成到错误目录",
     "输出文件不在预期位置", "提示",
     "用 `-o 目标路径` 显式指定；注意脚本只写文件不建目录", "开发", "记入周报"),
    ("领域参数非法",
     "命令行报 invalid choice", "提示",
     "看报错里列出的 choices，或用不带参数的方式查看可用领域", "开发", "当场处理"),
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
    ap = argparse.ArgumentParser(description='生成看板需求包')
    ap.add_argument('--domain', default='quality', choices=list(KPI))
    ap.add_argument('-o', '--out')
    a = ap.parse_args()
    h = build(a.domain)
    out = a.out or ('dashboard_%s.html' % a.domain)
    with open(out, 'w', encoding='utf-8') as f:
        f.write(h)
    print('已生成 %s（%d 字节）' % (out, len(h)))


if __name__ == '__main__':
    main()
