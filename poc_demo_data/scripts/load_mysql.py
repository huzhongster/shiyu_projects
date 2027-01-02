# -*- coding: utf-8 -*-
"""
MySQL 灌入脚本（调用本机 mysql 客户端）
========================================
依次执行：
    1) sql/01_mysql_ddl.sql    建库建表
    2) sql/02_mysql_load.sql   LOAD DATA LOCAL INFILE 灌入 output/csv/*.csv
    3) sql/05_verify_counts.sql 验收：输出各表行数

前置条件：
    - 本机装有 MySQL 客户端（mysql 在 PATH 中，或用 --mysql 指定完整路径）
    - 目标实例允许 local-infile（服务端 local_infile=1）

用法：
    python load_mysql.py --host 127.0.0.1 --port 3306 --user root --password <pwd>
"""

import argparse
import os
import subprocess as sp
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SQL_DIR = os.path.join(HERE, '..', 'sql')


def run_sql(args, sql_file, capture=False):
    """通过 stdin 管道把 SQL 文件喂给 mysql 客户端（Windows 下最稳的方式）"""
    cmd = [args.mysql, '--local-infile=1', '--default-character-set=utf8mb4',
           '-h', args.host, '-P', args.port, '-u', args.user,
           '-p%s' % args.password]
    if capture:
        cmd += ['-t']
    with open(sql_file, 'rb') as f:
        return sp.run(cmd, stdin=f, capture_output=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--port', default='3306')
    ap.add_argument('--user', default='root')
    ap.add_argument('--password', required=True)
    ap.add_argument('--mysql', default='mysql', help='mysql 客户端路径，默认从 PATH 查找')
    args = ap.parse_args()

    for step, fname in [('1/3 建库建表', '01_mysql_ddl.sql'), ('2/3 灌入数据', '02_mysql_load.sql')]:
        path = os.path.join(SQL_DIR, fname)
        if not os.path.exists(path):
            print('缺少文件：%s（02_mysql_load.sql 需先运行 generate_data.py 生成）' % path)
            sys.exit(1)
        print('[%s] %s ...' % (step, fname))
        p = run_sql(args, path)
        if p.returncode != 0:
            print('失败：%s' % p.stderr.decode('utf-8', 'replace')[:800])
            sys.exit(2)
        print('  完成')

    verify = os.path.join(SQL_DIR, '05_verify_counts.sql')
    if os.path.exists(verify):
        print('[3/3 验收] 各表行数：')
        p = run_sql(args, verify, capture=True)
        print(p.stdout.decode('utf-8', 'replace') or p.stderr.decode('utf-8', 'replace'))


if __name__ == '__main__':
    main()
