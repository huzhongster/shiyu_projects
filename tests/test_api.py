#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BaaS 2.3.8 存证溯源接口 —— 联调测试脚本
=========================================
依据文档：《存证溯源API接口文档-2.3.8》
依赖：Python 3.7+，仅标准库（无需 pip install）

覆盖接口
--------
1.1 批量存证   POST {base}/ledgertrace/batchUpChain
1.2 查询       POST {base}/ledgertrace/traceInfoList
1.3 数据上链   POST {base}/ledgertrace/upChain
1.4 取重加密   POST {base}/ledgertrace/collectShards
1.5 合约调用   POST {base}/contract/execute

用法
----
  python test_api.py sign                        # 只看签名/请求头
  python test_api.py upchain                     # 单条上链（不加密）
  python test_api.py upchain --encrypt 1         # 单条上链（AES 对称加密，key 由服务端生成）
  python test_api.py batch --count 3             # 批量存证 3 条
  python test_api.py query --data-id 0x...       # 按 dataId 查询（可多次传）
  python test_api.py shards --data-id 0x... --hash 0x...   # 取重加密碎片
  python test_api.py contract --abi-file abi.json --contract-address zltc_xxx \
                             --method save --args '["222"]'
  python test_api.py smoke                       # 端到端：上链 → 查询

配置优先级：命令行 > 环境变量 > 下方 CONFIG
环境变量名：BAAS_BASE_URL / BAAS_NODE_ID / BAAS_DEV_ID / BAAS_SECRET_KEY /
           BAAS_URI / BAAS_PASSWORD / BAAS_BUSINESS_ADDR

⚠ 安全提示：SECRET_KEY 等同于密码，请勿提交到 git。生产环境请改用环境变量注入。
"""

import argparse
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.request

# ---------------------------------------------------------------------------
# 默认配置（可用环境变量覆盖）
# ---------------------------------------------------------------------------
CONFIG = {
    # 网关地址：协议 + 主机 + 端口 + 固定前缀 /luc/api
    # 注意：与应用侧 JAC_BAAS_BASE_URL 口径一致（都带 /luc/api），无需手工增删
    "base_url": "http://192.168.190.112:4900/luc/api",

    # 形如 ZLTC{chainId}:{nodeId}。chainId 由本脚本自动从冒号前解析
    # 若报「链不存在」，把冒号后的节点号改成实际值
    "node_id": "ZLTC1:1",

    # 链管理 -> 网关管理 -> 开发者 id / 开发者 key
    "dev_id": "72042202937564466163",
    "secret_key": "TNGRO3RFB0YNRNK3FV45FXD7N3FF6D",

    # 链开发 -> 协议管理 -> 协议号（业务 id：55834574849）
    "uri": "55834574849",

    # BaaS 系统登录密码
    "password": "QicheJH1",

    # 链管理 -> 业务管理 -> 业务地址
    "business_addr": "zltc_YBomBNykwMqxm719giBL3VtYV4ABT9a8D",

    # 超时（秒）
    "timeout": 15,
}

ENV_MAP = {
    "base_url": "BAAS_BASE_URL",
    "node_id": "BAAS_NODE_ID",
    "dev_id": "BAAS_DEV_ID",
    "secret_key": "BAAS_SECRET_KEY",
    "uri": "BAAS_URI",
    "password": "BAAS_PASSWORD",
    "business_addr": "BAAS_BUSINESS_ADDR",
}


def cfg(key, cli_value=None):
    """取配置：命令行 > 环境变量 > CONFIG"""
    if cli_value not in (None, ""):
        return cli_value
    env = os.environ.get(ENV_MAP.get(key, ""), "")
    if env:
        return env
    return CONFIG.get(key)


# ---------------------------------------------------------------------------
# 1. 签名与请求头
# ---------------------------------------------------------------------------
def make_ts():
    """毫秒时间戳"""
    return int(time.time() * 1000)


def sign(dev_id, ts, secret_key):
    """cipher = hex(HmacSHA256(devId + ts, secretKey))，小写十六进制"""
    msg = f"{dev_id}{ts}".encode("utf-8")
    return hmac.new(secret_key.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def parse_chain_id(node_id):
    """从 ZLTC4:4 解析出 chainId=4（文档 1.1.1.3）"""
    try:
        head = node_id.split(":", 1)[0]
        digits = "".join(ch for ch in head if ch.isdigit())
        return int(digits) if digits else None
    except Exception:
        return None


def build_headers(node_id=None, dev_id=None, secret_key=None):
    """构造 5 个公共请求头"""
    node_id = cfg("node_id", node_id)
    dev_id = cfg("dev_id", dev_id)
    secret_key = cfg("secret_key", secret_key)
    ts = make_ts()
    return {
        "Content-Type": "application/json",
        "nodeId": node_id,
        "devId": dev_id,
        "ts": str(ts),
        "cipher": sign(dev_id, ts, secret_key),
    }, ts


# ---------------------------------------------------------------------------
# 2. HTTP 通道
# ---------------------------------------------------------------------------
def post(path, body, headers=None, timeout=None, silent=False):
    """POST JSON，返回 (http_status, 响应 dict 或原始文本)"""
    base = cfg("base_url").rstrip("/")
    url = base + path
    headers = headers or build_headers()[0]
    timeout = timeout or CONFIG["timeout"]
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")

    if not silent:
        print(f"\n>>> POST {url}")
        print(f">>> headers: {json.dumps(headers, ensure_ascii=False)}")
        print(f">>> body   : {json.dumps(body, ensure_ascii=False)}")

    req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            status = resp.status
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        status = e.code
        if not silent:
            print(f"<<< HTTP {status}（服务端返回错误体）")
    except urllib.error.URLError as e:
        if not silent:
            print(f"<<< 连接失败：{e.reason}")
            print("    检查项：base_url 是否正确 / 端口是否开放 / 本机是否在该内网 / 是否需要代理")
        return None, None
    except Exception as e:
        if not silent:
            print(f"<<< 请求异常：{type(e).__name__}: {e}")
        return None, None

    if not silent:
        print(f"<<< HTTP {status}")
    try:
        data = json.loads(raw)
        if not silent:
            print(f"<<< resp   : {json.dumps(data, ensure_ascii=False, indent=2)}")
    except json.JSONDecodeError:
        data = raw
        if not silent:
            print(f"<<< resp   : {raw[:2000]}")
    return status, data


def ok(resp):
    """code == 200 视为成功"""
    return isinstance(resp, dict) and str(resp.get("code")) == "200"


# ---------------------------------------------------------------------------
# 3. 各接口
# ---------------------------------------------------------------------------
def api_batch_up_chain(data_items, uri=None, password=None, business_addr=None):
    """1.1 批量存证。data_items 为 list[dict]，每项 ChainDataVo"""
    body = {
        "uri": cfg("uri", uri),
        "password": cfg("password", password),
        "dataList": data_items,
        "businessAddr": cfg("business_addr", business_addr),
    }
    return post("/ledgertrace/batchUpChain", body)


def api_up_chain(data, encrypt_flag=0, key=None, data_id=None,
                 uri=None, password=None, business_addr=None):
    """1.3 数据上链。encrypt_flag: 0 不加密 / 1 AES 对称 / 2 代理重加密"""
    if isinstance(data, (dict, list)):
        data = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    body = {
        "uri": cfg("uri", uri),
        "password": cfg("password", password),
        "businessAddr": cfg("business_addr", business_addr),
        "data": data,
        "encryptFlag": encrypt_flag,
    }
    if key:
        body["key"] = key
    if data_id:
        body["dataId"] = data_id
    return post("/ledgertrace/upChain", body)


def api_query(data_ids, chain_id=None, node_id=None, silent=False):
    """1.2 查询。data_ids 为 dataId 字符串列表，建议 <=1000"""
    if isinstance(data_ids, str):
        data_ids = [data_ids]
    cid = chain_id if chain_id is not None else parse_chain_id(cfg("node_id"))
    body = {"chainId": cid, "dataIdList": list(data_ids)}
    headers = build_headers(node_id=node_id)[0] if node_id else None
    return post("/ledgertrace/traceInfoList", body, headers=headers, silent=silent)


def api_collect_shards(data_id, data_hash):
    """1.4 获取重加密数据（返回碎片，需 SDK 解密）"""
    body = {"dataId": data_id, "hash": data_hash}
    return post("/ledgertrace/collectShards", body)


def api_contract_execute(abi, contract_address, method, arguments,
                         language="solidity", block_chain_id=None, password=None):
    """1.5 合约调用"""
    if not isinstance(abi, str):
        abi = json.dumps(abi, ensure_ascii=False, separators=(",", ":"))
    body = {
        "abi": abi,
        "blockChainId": block_chain_id or cfg("node_id").split(":", 1)[0][4:],
        "contractAddress": contract_address,
        "language": language,
        "method": method,
        "password": cfg("password", password),
        "_arguments": arguments,
    }
    return post("/contract/execute", body)


# ---------------------------------------------------------------------------
# 4. 命令行
# ---------------------------------------------------------------------------
def cmd_sign(args):
    headers, ts = build_headers()
    print("签名要素：")
    print(f"  devId      = {cfg('dev_id')}")
    print(f"  ts         = {ts}")
    print(f"  devId+ts   = {cfg('dev_id')}{ts}")
    print(f"  secretKey  = {'*' * 8}{cfg('secret_key')[-6:]}")
    print(f"  cipher     = {headers['cipher']}")
    print("\n完整请求头：")
    print(json.dumps(headers, ensure_ascii=False, indent=2))
    print(f"\nbase_url   = {cfg('base_url')}")
    print(f"nodeId     = {cfg('node_id')}  → chainId = {parse_chain_id(cfg('node_id'))}")
    print(f"uri        = {cfg('uri')}")
    print(f"businessAddr = {cfg('business_addr')}")


def cmd_upchain(args):
    data = args.data or json.dumps({"ceshiziduan": "baas-smoke"},
                                   ensure_ascii=False, separators=(",", ":"))
    status, resp = api_up_chain(data, encrypt_flag=args.encrypt, key=args.key,
                                data_id=args.data_id)
    if ok(resp):
        d = resp.get("data") or {}
        print(f"\n[成功] dataId={d.get('dataId')}  hash={d.get('hash')}  account={d.get('account')}")
        if d.get("key"):
            print(f"[注意] 服务端生成的对称加密 key：{d.get('key')}（请自行保存）")
    else:
        print("\n[失败] 见上方响应 code / message")


def cmd_batch(args):
    items = [{"data": json.dumps({"ceshiziduan": f"baas-smoke-{i}"},
                                 ensure_ascii=False, separators=(",", ":")),
              "encryptFlag": args.encrypt} for i in range(args.count)]
    status, resp = api_batch_up_chain(items)
    if ok(resp):
        results = (resp.get("data") or {}).get("traceDataResults") or []
        print(f"\n[成功] 上链 {len(results)} 条：")
        for r in results:
            print(f"  {r.get('dataId')}  {r.get('entityDataInfo')}")
        print(f"account = {(resp.get('data') or {}).get('account')}")
    else:
        print("\n[失败] 见上方响应 code / message")


def cmd_query(args):
    status, resp = api_query(args.data_id)
    if ok(resp) and isinstance(resp.get("data"), list):
        print(f"\n[成功] 命中 {len(resp['data'])} 条：")
        for r in resp["data"]:
            ts = r.get("timestamp")
            when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)) if ts else "-"
            print(f"  dataId      = {r.get('dataId')}")
            print(f"  上链时间    = {ts} ({when})")
            print(f"  区块高度    = {r.get('blockNumber')}")
            print(f"  dataHash    = {r.get('dataHash')}")
            print(f"  dataDetails = {r.get('dataDetails')}")
            print(f"  chainId     = {r.get('chainId')}")
    else:
        print("\n[失败] 见上方响应 code / message")


def cmd_shards(args):
    status, resp = api_collect_shards(args.data_id, args.hash)
    if ok(resp):
        d = resp.get("data") or {}
        cf = d.get("cfList") or []
        print(f"\n[成功] 碎片 {len(cf)} 片，cipherText 长度 {len(d.get('cipherText') or '')}")
        print("提示：cfList / cipherText 需交给 reencrypt-1.0-SNAPSHOT.jar 解密")
    else:
        print("\n[失败] 见上方响应 code / message")


def cmd_contract(args):
    abi = args.abi
    if args.abi_file:
        with open(args.abi_file, "r", encoding="utf-8") as f:
            abi = f.read()
    if not abi:
        print("缺少 --abi-file 或 --abi")
        return
    try:
        arguments = json.loads(args.args) if args.args else []
    except json.JSONDecodeError:
        print("--args 需为 JSON 数组，如 '[\"222\"]'")
        return
    status, resp = api_contract_execute(abi, args.contract_address, args.method,
                                        arguments, language=args.language,
                                        block_chain_id=args.chain_id)
    if ok(resp):
        d = resp.get("data") or {}
        print(f"\n[成功] hash={d.get('hash')}  block={d.get('blockNumber')}  "
              f"success={d.get('success')}  jouleUsed={d.get('jouleUsed')}")
        print(f"contractRet = {d.get('contractRet')}")
    else:
        print("\n[失败] 见上方响应 code / message")


def cmd_smoke(args):
    """端到端：1.3 上链 → 1.2 查询 → 1.1 批量存证"""
    print("=" * 70)
    print("冒烟测试开始：数据上链 → 查询 → 批量存证")
    print("=" * 70)

    print("\n[1/3] 数据上链（encryptFlag=0 不加密）")
    payload = {"ceshiziduan": "baas-smoke"}
    _, r1 = api_up_chain(payload, encrypt_flag=0)
    if not ok(r1):
        print("\n✗ 数据上链失败，后续步骤跳过")
        return
    data_id = (r1.get("data") or {}).get("dataId")
    data_hash = (r1.get("data") or {}).get("hash")
    print(f"✓ 上链成功 dataId={data_id}")

    print("\n[2/3] 按 dataId 查询")
    _, r2 = api_query([data_id])
    if ok(r2) and isinstance(r2.get("data"), list) and r2["data"]:
        item = r2["data"][0]
        print(f"✓ 查询成功 blockNumber={item.get('blockNumber')} "
              f"dataDetails={item.get('dataDetails')}")
        if item.get("dataHash") and item.get("dataHash") != data_hash:
            print(f"! dataHash 与上链返回值不一致：{item.get('dataHash')} vs {data_hash}")
    else:
        print("✗ 查询失败")

    print("\n[3/3] 批量存证（2 条）")
    items = [{"data": json.dumps({"ceshiziduan": f"baas-smoke-{i}"},
                                   ensure_ascii=False, separators=(",", ":")),
              "encryptFlag": 0}
             for i in range(2)]
    _, r3 = api_batch_up_chain(items)
    if ok(r3):
        n = len((r3.get("data") or {}).get("traceDataResults") or [])
        print(f"✓ 批量存证成功，共 {n} 条")
    else:
        print("✗ 批量存证失败")

    print("\n" + "=" * 70)
    print("冒烟测试结束")
    print("=" * 70)


def cmd_probe(args):
    """只读探测：扫描 chainId，找出 devId 所属的链（只调查询接口，不写链）"""
    if args.ids:
        ids = [x.strip() for x in args.ids.split(",") if x.strip()]
    else:
        ids = [str(i) for i in range(args.start, args.end + 1)]

    print("=" * 84)
    print("链归属探测（只读）：逐个 chainId 调 1.2 查询，用不存在的 dataId 试探")
    print(f"待测 {len(ids)} 个：{ids[0]} ... {ids[-1]}")
    print("判读：message 提到『开发者id』= 非本链；提示数据不存在/查不到 = 该链校验已通过")
    print("=" * 84)
    print(f"{'chainId':>8}  {'nodeId':<14} {'code':<6} {'结论':<8} message")
    print("-" * 84)

    hits = []
    failed = False
    for cid in ids:
        suffix = cid if args.node_suffix is None else args.node_suffix
        node = f"ZLTC{cid}:{suffix}"
        status, resp = api_query(["0x0"], chain_id=int(cid), node_id=node, silent=True)

        if resp is None:
            print(f"{cid:>8}  {node:<14} {'-':<6} {'连接失败':<8} 地址不可达，停止探测")
            failed = True
            break

        code = resp.get("code") if isinstance(resp, dict) else "-"
        msg = (resp.get("message") if isinstance(resp, dict) else str(resp)) or ""
        msg = str(msg).replace("\n", " ")[:44]

        if "开发者" in msg:
            verdict = "非本链"
        elif "不存在" in msg or "无此链" in msg or "not" in msg.lower():
            verdict = "链不存在"
        else:
            verdict = "候选★"
            hits.append((cid, node, code, msg))
        print(f"{cid:>8}  {node:<14} {str(code):<6} {verdict:<8} {msg}")

    print("-" * 84)
    if failed:
        print("探测中断：请先确认 base_url 可访问。")
    elif hits:
        print("命中候选：")
        for cid, node, code, msg in hits:
            print(f"  chainId={cid}  nodeId={node}  code={code}  message={msg}")
        cid, node = hits[0][0], hits[0][1]
        print("\n下一步：把 CONFIG['node_id'] 改成下面这个，再跑冒烟：")
        print(f'  "node_id": "{node}",')
        print(f"  chainId 会自动解析为 {cid}")
        print("\n  python test_api.py smoke")
    else:
        print("1~N 范围内没找到本链。请从 BaaS 控制台直接取 nodeId：")
        print("  浏览器 F12 → Network → 任选一个控制台自身的请求 → 请求头里看 nodeId")


def main():
    # Windows 控制台中文输出
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    p = argparse.ArgumentParser(description="BaaS 2.3.8 存证溯源接口测试脚本")
    sub = p.add_subparsers(dest="cmd")

    sub.add_parser("sign", help="只打印签名与请求头").set_defaults(func=cmd_sign)

    sp = sub.add_parser("upchain", help="1.3 数据上链")
    sp.add_argument("--data", help="上链数据（字符串）；不传则用随机测试 JSON")
    sp.add_argument("--encrypt", type=int, default=0, choices=[0, 1, 2],
                    help="0 不加密(默认) / 1 AES 对称 / 2 代理重加密")
    sp.add_argument("--key", help="对称加密 key，不传由服务端生成")
    sp.add_argument("--data-id", help="更新已有数据时传")
    sp.set_defaults(func=cmd_upchain)

    sp = sub.add_parser("batch", help="1.1 批量存证")
    sp.add_argument("--count", type=int, default=3, help="条数，建议 20-50 以内")
    sp.add_argument("--encrypt", type=int, default=0, choices=[0, 1])
    sp.set_defaults(func=cmd_batch)

    sp = sub.add_parser("query", help="1.2 查询")
    sp.add_argument("--data-id", required=True, action="append",
                    help="可重复传，如 --data-id 0xaaa --data-id 0xbbb")
    sp.set_defaults(func=cmd_query)

    sp = sub.add_parser("shards", help="1.4 获取重加密数据")
    sp.add_argument("--data-id", required=True)
    sp.add_argument("--hash", required=True)
    sp.set_defaults(func=cmd_shards)

    sp = sub.add_parser("contract", help="1.5 合约调用")
    sp.add_argument("--abi-file", help="合约 ABI 所在 JSON 文件")
    sp.add_argument("--abi", help="ABI 字符串（与 --abi-file 二选一）")
    sp.add_argument("--contract-address", required=True)
    sp.add_argument("--method", required=True)
    sp.add_argument("--args", help="JSON 数组，如 '[\"222\"]'")
    sp.add_argument("--language", default="solidity", choices=["solidity", "java", "go"])
    sp.add_argument("--chain-id", help="不传则取 nodeId 冒号前的数字")
    sp.set_defaults(func=cmd_contract)

    sp = sub.add_parser("smoke", help="端到端冒烟：上链 → 查询 → 批量")
    sp.set_defaults(func=cmd_smoke)

    sp = sub.add_parser("probe", help="只读探测链 id（报 devId 不属于该链时用）")
    sp.add_argument("--start", type=int, default=1, help="链 id 起始（默认 1）")
    sp.add_argument("--end", type=int, default=20, help="链 id 结束（默认 20）")
    sp.add_argument("--ids", help="直接指定，如 900,4,2（优先于 start/end）")
    sp.add_argument("--node-suffix", help="强制节点号，如 --node-suffix 1 → ZLTC4:1")
    sp.set_defaults(func=cmd_probe)

    args = p.parse_args()
    if not getattr(args, "func", None):
        p.print_help()
        return
    args.func(args)


if __name__ == "__main__":
    main()
