# -*- coding: utf-8 -*-
"""
TDengine 灌入脚本（纯标准库，零依赖）
====================================
把 ``output/tdengine/*.sql``（由 generate_data.py 生成）通过 TDengine 3.x 的
REST 接口 ``POST /rest/sql`` 逐条执行。**不需要安装 taos / taosd 客户端**，
只要服务端的 6041 端口可达。

用法::

    # 按顺序灌：建库建表 → 建子表 → 4 批数据 → 验收查询
    python scripts/load_tdengine.py output/tdengine/0*.sql

    # 只看会发多少条语句，不真发
    python scripts/load_tdengine.py output/tdengine/00_create_ddl.sql --dry-run

    # 换实例（认证方式：Basic user/password，或 --token 走 Authorization: Taosd）
    python scripts/load_tdengine.py output/tdengine/02_insert_equip_01.sql \\
        --url http://10.0.0.5:6041 --user root --password CHANGE_ME

注意：
    1. REST 接口**一次只能发一条语句**，所以本脚本按 ``;`` 切分后逐条 POST；
       文件里的 ``--`` 注释行会被剔除（REST 不接受多语句 + 注释混排）。
    2. INSERT 语句已按 ``ts`` 升序生成，且每条最多 500 行（TDengine 单条
       INSERT 的 4096 行/1MB 限制的安全区），**不要重排或合并**。
    3. 06 DDL 里含 ``CREATE DATABASE ... VGROUPS 8`` 等生产参数；本机若是
       单节点沙箱，``support_vnodes`` 可能小于 8，需把 VGROUPS 调成 1 再建，
       否则报 ``code=954 Vnodes exhausted``。
"""

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
TD_DIR = os.path.join(HERE, '..', 'output', 'tdengine')

#: 单条语句超过多少字节就提示（TDengine 单条 SQL 建议 < 1 MB）
WARN_BYTES = 1024 * 1024


def split_statements(text):
    """按 ``;`` 切分 SQL 文件，剔除 ``--`` 注释行与空语句。"""
    lines = []
    for line in text.splitlines():
        if line.lstrip().startswith('--'):
            continue
        lines.append(line)
    out = []
    for chunk in '\n'.join(lines).split(';'):
        stmt = chunk.strip()
        if stmt:
            out.append(stmt)
    return out


def post(url, sql, user, password, token, timeout):
    """发一条语句，返回 (code, rows, data, desc)。"""
    body = sql.encode('utf-8')
    req = urllib.request.Request(url, data=body, method='POST')
    req.add_header('Content-Type', 'text/plain; charset=utf-8')
    if token:
        req.add_header('Authorization', 'Taosd ' + token)
    else:
        raw = ('%s:%s' % (user, password)).encode('utf-8')
        req.add_header('Authorization', 'Basic ' + base64.b64encode(raw).decode('ascii'))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = resp.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as exc:            # 4xx/5xx 也带 JSON 错误体
        payload = exc.read().decode('utf-8', 'replace')
    except urllib.error.URLError as exc:
        return -1, 0, [], '连接失败: %s（检查 --url 与服务端 6041 端口）' % exc.reason

    try:
        doc = json.loads(payload)
    except ValueError:
        return -1, 0, [], '响应不是 JSON: %s' % payload[:200]
    return (
        int(doc.get('code', -1)),
        int(doc.get('rows', 0) or 0),
        doc.get('data') or [],
        str(doc.get('desc') or ''),
    )


def _repo_root():
    """仓库根目录（本脚本在 ``poc_demo_data/scripts/`` 下）。"""
    return os.path.dirname(os.path.dirname(HERE))


def load_td_defaults(env=None):
    """按运行环境解析 TDengine 连接参数（配置文件 < ``JAC_TDENGINE_*``）。

    仓库内运行时借 ``skills/_shared/jac_env`` 做「``config/db_config.json`` +
    ``config/env/{env}/db_config.json``」合并；现场只拷走 ``poc_demo_data/`` 时
    找不到该模块，自动退化成纯环境变量 —— 保持本脚本"零依赖"的部署特性。

    Returns:
        ``(env_name, cfg)``；``cfg`` 可能为空 dict。
    """
    root = _repo_root()
    shared = os.path.join(root, 'skills', '_shared')
    name = (env or os.environ.get('JAC_ENV') or 'test').strip().lower() or 'test'
    if not os.path.isdir(shared):
        return name, {}
    if shared not in sys.path:
        sys.path.insert(0, shared)
    try:
        import jac_env
        import jac_paths
    except Exception:                                    # 现场精简部署
        return name, {}
    try:
        name = jac_paths.resolve_env(env or os.environ.get('JAC_ENV'))
        os.environ['JAC_ENV'] = name
        jac_env.load_env_profile(name)
        seg = jac_env.config_section('db_config', 'tdengine', name)
        return name, (seg if isinstance(seg, dict) else {})
    except Exception as exc:                             # 环境名拼错 / 配置损坏
        print('[WARN] 环境解析失败，只用环境变量：%s' % exc, file=sys.stderr)
        return name, {}


def _arg_value(argv, flag):
    """从原始 argv 里取 ``--flag X`` / ``--flag=X``（argparse 之前就要用）。"""
    for i, tok in enumerate(argv):
        if tok == flag and i + 1 < len(argv):
            return argv[i + 1]
        if tok.startswith(flag + '='):
            return tok.split('=', 1)[1]
    return None


def main():
    env_name, td = load_td_defaults(_arg_value(sys.argv[1:], '--env'))
    ap = argparse.ArgumentParser(description='TDengine REST 灌入（纯标准库）')
    ap.add_argument('files', nargs='*', help='要执行的 .sql 文件；留空则跑 %s/0*.sql' % TD_DIR)
    ap.add_argument('--env', '-e', default=None,
                    help='运行环境 test / prod（默认取 JAC_ENV，否则 test）')
    ap.add_argument('--url',
                    default=os.environ.get('JAC_TDENGINE_URL') or td.get('url')
                    or 'http://127.0.0.1:6041',
                    help='REST 基地址（环境变量 > 配置文件 > 默认值）')
    ap.add_argument('--user', default=os.environ.get('JAC_TDENGINE_USER') or td.get('user') or 'root')
    ap.add_argument('--password',
                    default=os.environ.get('JAC_TDENGINE_PASSWORD')
                    or td.get('password') or 'CHANGE_ME')
    ap.add_argument('--token', default=os.environ.get('JAC_TDENGINE_TOKEN') or td.get('token') or '',
                    help='非空时改用 Authorization: Taosd <token>')
    ap.add_argument('--timeout', type=float, default=60.0)
    ap.add_argument('--dry-run', action='store_true', help='只统计语句数，不发送')
    ap.add_argument('--stop-on-error', action='store_true', help='遇错立即退出（默认继续并汇总）')
    ap.add_argument('--quiet', action='store_true', help='不打印每条语句的结果')
    args = ap.parse_args()

    endpoint = args.url.rstrip('/') + '/rest/sql'
    print('[env ] %s → %s' % (env_name, endpoint))
    files = list(args.files)
    if not files and os.path.isdir(TD_DIR):
        files = sorted(os.path.join(TD_DIR, n) for n in os.listdir(TD_DIR) if n.endswith('.sql'))

    total_ok = total_fail = 0
    started = time.time()
    for path in files:
        if not os.path.exists(path):
            print('[跳过] 文件不存在: %s' % path)
            total_fail += 1
            continue
        with open(path, encoding='utf-8') as f:
            stmts = split_statements(f.read())
        print('\n== %s (%d 条语句)' % (os.path.basename(path), len(stmts)))
        ok = fail = 0
        for i, stmt in enumerate(stmts, 1):
            head = ' '.join(stmt.split())[:90]
            size = len(stmt.encode('utf-8'))
            if args.dry_run:
                print('  [dry] %3d  %6d B  %s' % (i, size, head))
                ok += 1
                continue
            if size > WARN_BYTES and not args.quiet:
                print('  [warn] 第 %d 条 %d B，超过 1 MB 建议拆小' % (i, size))
            code, rows, data, desc = post(endpoint, stmt, args.user, args.password,
                                          args.token, args.timeout)
            if code == 0:
                ok += 1
                if not args.quiet:
                    extra = ''
                    if data and len(data) <= 8:
                        extra = '  -> %s' % data
                    elif rows:
                        extra = '  rows=%d' % rows
                    print('  [ok] %3d  %s%s' % (i, head, extra))
            else:
                fail += 1
                print('  [fail] %3d  code=%d %s\n         SQL: %s' % (i, code, desc, head))
                if args.stop_on_error:
                    print('\n已中止（--stop-on-error）。')
                    return 2
        print('  -- %s: ok=%d fail=%d' % (os.path.basename(path), ok, fail))
        total_ok += ok
        total_fail += fail

    elapsed = time.time() - started
    print('\n完成：ok=%d fail=%d，用时 %.1f s' % (total_ok, total_fail, elapsed))
    if total_fail:
        print('有失败语句。常见原因：')
        print('  code=9728 -> 列名撞保留字（本套件已把 event_type 改成 event_kind）')
        print('  code=9753 -> KEEP 或 SS_KEEPLOCAL 小于 3 × DURATION')
        print('  code=954  -> 单节点 vnodes 不够，把 CREATE DATABASE 的 VGROUPS 调小')
        print('  连接失败   -> 服务端 6041 未起，或 --url/口令不对')
    return 1 if total_fail else 0


if __name__ == '__main__':
    sys.exit(main())
