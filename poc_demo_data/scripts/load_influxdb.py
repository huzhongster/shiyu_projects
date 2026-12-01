# -*- coding: utf-8 -*-
"""
InfluxDB 2.x 灌入脚本（纯标准库，零依赖）
=========================================
把 output/influx/*.lp（line protocol）分批写入 InfluxDB。

用法：
    python load_influxdb.py --url http://localhost:8086 --org jac --bucket poc_ts \
        --token <your-token> [--dir ../output/influx] [--batch 5000]

说明：
    - bucket 需预先创建（或先执行：influx bucket create -n poc_ts -o jac）
    - 每批默认 5000 行，约 40 万点几分钟内可灌完
    - 失败会打印 HTTP 状态码与响应体并中止
"""

import argparse
import gzip
import os
import sys
import urllib.request
import urllib.error


def post_batch(url, token, org, bucket, lines, precision='ns'):
    api = '%s/api/v2/write?org=%s&bucket=%s&precision=%s' % (url.rstrip('/'), org, bucket, precision)
    data = gzip.compress('\n'.join(lines).encode('utf-8'))
    req = urllib.request.Request(api, data=data, method='POST', headers={
        'Authorization': 'Token ' + token,
        'Content-Type': 'text/plain; charset=utf-8',
        'Content-Encoding': 'gzip',
    })
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status
    except urllib.error.HTTPError as e:
        body = e.read().decode('utf-8', 'replace')[:500]
        raise RuntimeError('HTTP %s: %s' % (e.code, body))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--url', default='http://localhost:8086')
    ap.add_argument('--org', default='jac')
    ap.add_argument('--bucket', default='poc_ts')
    ap.add_argument('--token', required=True)
    ap.add_argument('--dir', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'output', 'influx'))
    ap.add_argument('--batch', type=int, default=5000)
    args = ap.parse_args()

    lp_files = sorted(f for f in os.listdir(args.dir) if f.endswith('.lp'))
    if not lp_files:
        print('目录下没有 .lp 文件：%s（先运行 generate_data.py）' % args.dir)
        sys.exit(1)

    total = 0
    for fname in lp_files:
        path = os.path.join(args.dir, fname)
        batch, count = [], 0
        with open(path, encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                batch.append(line)
                if len(batch) >= args.batch:
                    post_batch(args.url, args.token, args.org, args.bucket, batch)
                    count += len(batch)
                    batch = []
        if batch:
            post_batch(args.url, args.token, args.org, args.bucket, batch)
            count += len(batch)
        total += count
        print('  %-40s %8d 点  [OK]' % (fname, count))
    print('全部完成，共写入 %d 点。' % total)


if __name__ == '__main__':
    main()
