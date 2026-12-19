# BaaS 2.3.8 存证溯源接口文档

> 本文档由《存证溯源API文档-2.3.8_.pdf》（编号 No.1，共 25 页）完整整理而成，覆盖全部 5 个 HTTP 接口与重加密 SDK 说明。

## 文档信息

| 项目 | 内容 |
| --- | --- |
| 文档编号 | No.1 |
| 文档版本 | v2.3.8 |
| 文档名称 | BaaS 2.3.8 存证溯源接口文档 |
| 提供方 | 安徽中科晶格技术有限公司（Anhui Zhongke Jingge Technologies Co., Ltd.） |
| 协议类型 | http |
| 接口数量 | 5 个业务接口 + 1 个重加密 SDK |

### 版本记录

| 版本 | 修订说明 | 编制/日期 | 编制人 |
| --- | --- | --- | --- |
| 2.3.5 | 编写接口文档 | 2024.02.04 | 郝泽明 |
| 2.3.5 | 添加参数获取位置 | 2024.06.12 | 伍俊 |
| 2.3.8 | 接口参数调整及代理重加密支持 | 2024.10.28 | 伍俊 |

---

## 1 概述

BaaS（Blockchain as a Service）存证溯源服务以 HTTP 接口方式对外提供区块链存证能力，业务方通过统一网关路径 `/luc/api/**` 调用，实现数据上链、链上数据查询、代理重加密数据的获取与解密，以及智能合约调用。

### 1.1 接入要素

| 要素 | 说明 |
| --- | --- |
| 服务地址 | BaaS 网关地址（由中科晶格提供），业务路径统一以 `/luc/api` 为前缀 |
| 请求方式 | 全部接口均为 `POST` |
| 协议类型 | `http` |
| 数据格式 | 请求与响应均为 `application/json`（JSON 字符串字段需转义） |
| 鉴权方式 | 请求头签名：`devId` + `ts` + `cipher`（HmacSHA256 加签，详见 2.2） |
| 链定位 | 请求头 `nodeId`（形如 `ZLTC4:4`），请求体 `chainId` / `blockChainId` |
| 业务身份 | 请求体 `uri`（协议号）+ `password`（BaaS 登录密码） |

### 1.2 接口清单

| 序号 | 接口名称 | 请求地址 | 方式 | 用途 |
| --- | --- | --- | --- | --- |
| 1.1 | 批量存证 | `/luc/api/ledgertrace/batchUpChain` | POST | 批量上链存证数据（支持批次，建议 20-50 条） |
| 1.2 | 查询 | `/luc/api/ledgertrace/traceInfoList` | POST | 按 dataId 批量查询链上存证数据 |
| 1.3 | 数据上链 | `/luc/api/ledgertrace/upChain` | POST | 单条数据上链，支持不加密/对称加密/代理重加密 |
| 1.4 | 获取重加密数据 | `/luc/api/ledgertrace/collectShards` | POST | 获取重加密碎片，配合 SDK 解密 |
| 1.5 | 合约调用 | `/luc/api/contract/execute` | POST | 调用链上智能合约方法 |

---

## 2 公共约定（所有接口通用）

### 2.1 请求头

以下 5 个请求头为**全部接口**（1.1 ~ 1.5）的公共参数，传值方式完全一致。

| 参数名 | 参数类型 | 参数值 | 是否必填 | 说明 |
| --- | --- | --- | --- | --- |
| Content-Type | String | `application/json` | Y | 固定值 |
| nodeId | String | — | Y | 形如 ZLTC 链 id：节点 nodeId 格式，`ZLTC4:4` |
| devId | String | — | Y | 开发者 id，获取方式见 2.1.1 |
| ts | long | — | Y | Long 类型的毫秒时间戳（当前时间戳） |
| cipher | String | — | Y | 签名，签名需要的加盐 secretKey 信息由中科提供，签名算法见 2.2 |

### 2.1.1 devId 与 secretKey 的获取方式

登录 BaaS 系统后：

1. **开发者 id（devId）**：链管理 → 网关管理 → 复制开发者 id
2. **开发者 key（secretKey）**：链管理 → 网关管理 → 复制开发者 key

> secretKey 由中科晶格提供，需妥善保管，不可暴露在前端或日志中。

### 2.1.2 请求参数获取位置

| 参数 | 获取位置 |
| --- | --- |
| `chainId` | 打开浏览器管理工具，打开任意接口的请求，从请求头中找到 `nodeId` 字段，链 id 为 `ZLTC` 之后、`:` 之前的数字（如 `ZLTC4:4` → `4`） |
| `uri`（协议号） | BaaS 的「链开发 → 协议管理 → 协议号」中获取 |
| `password` | BaaS 系统的登录密码 |
| `businessAddr` | 业务地址 |
| `devId` / `secretKey` | 见 2.1.1 |

### 2.2 cipher 签名算法

**签名要素**：`data` 字节数组由 `devId + ts` 组成的字符串转成字节数组（UTF-8），`secretKey` 为开发者 key；算法为 **HmacSHA256**，输出小写十六进制字符串。

```java
private static final String ALGORITHM = "HmacSHA256";

public static String encrypt(byte[] data, String secretKey) throws Exception {
    if (StringUtils.isBlank(secretKey)) {
        throw new Exception("secretKey cannot be empty!");
    }
    javax.crypto.spec.SecretKeySpec secretKeySpec =
            new SecretKeySpec(secretKey.getBytes(), ALGORITHM);
    javax.crypto.Mac sha256Mac = Mac.getInstance(ALGORITHM);
    sha256Mac.init(secretKeySpec);
    byte[] digests = sha256Mac.doFinal(data);
    return byteToHex(digests);
}

private static String byteToHex(byte[] data) {
    if (data == null || data.length < 1) {
        return null;
    }
    StringBuilder hex = new StringBuilder();
    for (byte b : data) {
        int h = b & 0XFF;
        if (h < 16) {
            hex.append("0");
        }
        hex.append(Integer.toHexString(h));
    }
    return hex.toString();
}
```

**调用 Demo**：

```java
String devId = "91050077288550457705";
long ts = System.currentTimeMillis();
String secretKey = "4XTZOEI7XBWIBTXWDZRNKH2XM5SQKL";

String params = devId + ts;
String cipher = HmacSHA256Utils.encrypt(
        params.getBytes(StandardCharsets.UTF_8), secretKey);

boolean check = HmacSHA256Utils.verify(
        params.getBytes(StandardCharsets.UTF_8), secretKey, cipher);
log.info("校验结果:{}", check);
```

> 注意：`ts` 与 `cipher` 必须成对使用——服务端会用请求头中的 `ts` 重新计算签名并比对，二者的时间窗口不宜过大。

### 2.3 统一响应结构

除 1.2 查询接口的 `data` 为数组外，所有接口的响应外壳一致：

| 参数名 | 数据类型 | 参数说明 | 是否必填 | 示例 |
| --- | --- | --- | --- | --- |
| code | Integer | 状态码 | Y | 状态码，200 表示成功，其他均为失败 |
| data | String | 返回数据 | Y | 见各接口「响应 data」表格 |
| message | String | 提示信息 | Y | 提示信息（成功时为「成功」） |

> 文档未定义除 200 之外的具体错误码枚举，调用方应按「code != 200 即失败，结合 message 提示排查」处理。

---

## 3 接口详情

### 3.1 批量存证

**接口描述**：批量存证接口，一次性将多条数据上链。

| 项目 | 内容 |
| --- | --- |
| 请求地址 | `/luc/api/ledgertrace/batchUpChain` |
| 请求方式 | POST |
| 协议类型 | http |
| 请求头 | 与 2.1 公共同一套，见 2.1 |

#### 3.1.1 请求体

| 参数名 | 数据类型 | 参数类型 | 是否必填 | 说明 | 示例 |
| --- | --- | --- | --- | --- | --- |
| uri | String | Body | Y | 协议号 | "55834574849" |
| password | String | Body | Y | 身份密码，即登录密码 | — |
| dataList | List\<ChainDataVo\> | Body | Y | 上链数据，支持批次上链，批次数据量建议 20-50 内，具体参数见 3.1.2 | — |
| businessAddr | String | Body | Y | 业务地址 | — |

#### 3.1.2 dataList 元素 ChainDataVo

| 参数名 | 数据类型 | 参数类型 | 是否必填 | 说明 | 示例 |
| --- | --- | --- | --- | --- | --- |
| data | String | Body | Y | 上链数据（JSON 字符串需转义） | "{\"a\":1}" |
| dataId | String | Body | N | 更新数据时必传 | — |
| encryptFlag | String | Body | Y | 上链是否需要加密，加密方式为 AES，只需传 0、1：0-不加密、1-加密 | 0 |
| thirdBusinessKey | String | Body | N | 第三方的业务 key，方便更新上链数据对应的 dataId 信息；第三方需要保障 thirdBusinessKey 唯一 | — |

> 单批次建议 20-50 条，批次过大可能触发网关或链上超时。

#### 3.1.3 请求示例

```json
{
  "businessId": 1,
  "uri": "55834574849",
  "password": "AaCHANGE_ME",
  "dataList": [
    { "data": "{\"a\":1}", "encryptFlag": 0 },
    { "data": "{\"a\":2}", "encryptFlag": 0 },
    { "data": "{\"a\":3}", "encryptFlag": 0 }
  ]
}
```

#### 3.1.4 响应 data

| 参数名 | 数据类型 | 参数说明 | 是否必填 | 示例 |
| --- | --- | --- | --- | --- |
| traceDataResults | List\<TraceDataResult\> | 返回的交易数据 | Y | 见 3.1.5 |
| account | String | 上链账户 | Y | zltc_nD6qJAMYAXSJda6qV2NvkxWCtPQme2WqV |

#### 3.1.5 TraceDataResult

| 参数名 | 数据类型 | 参数说明 | 是否必填 | 示例 |
| --- | --- | --- | --- | --- |
| dataId | String | 返回的数据 id，后续查询上链数据需要用到 | Y | 0x2024020415130333640804822835214424 |
| entityDataInfo | String | 上链数据 | Y | "{\"a\":1}" |
| thirdBusinessKey | String | 跟入参一致，入参有传则返回 | N | — |

#### 3.1.6 响应示例

```json
{
  "code": 200,
  "message": "成功",
  "data": {
    "traceDataResults": [
      {
        "dataId": "0x2024020415130333640804822835214424",
        "entityDataInfo": "{\"a\":1}"
      },
      {
        "dataId": "0x2024020415130333645339703317095824",
        "entityDataInfo": "{\"a\":2}"
      },
      {
        "dataId": "0x2024020415130333607220432686852824",
        "entityDataInfo": "{\"a\":3}"
      }
    ],
    "account": "zltc_nD6qJAMYAXSJda6qV2NvkxWCtPQme2WqV"
  }
}
```

---

### 3.2 查询

**接口描述**：存证溯源数据查询，按 dataId 批量取回链上存证详情。

| 项目 | 内容 |
| --- | --- |
| 请求地址 | `/luc/api/ledgertrace/traceInfoList` |
| 请求方式 | POST |
| 协议类型 | http |
| 请求头 | 与 2.1 公共同一套，见 2.1 |

#### 3.2.1 请求体

| 参数名 | 数据类型 | 参数类型 | 是否必填 | 说明 | 示例 |
| --- | --- | --- | --- | --- | --- |
| chainId | Long | Body | Y | 链 id | 1 |
| dataIdList | List\<String\> | Body | Y | dataId 列表（3.1 接口返回的 dataId），支持批量查询，查询批次建议在 1000 | — |

#### 3.2.2 请求示例

```json
{
  "chainId": 4,
  "dataIdList": [
    "0x2024020513355820299807677685586124",
    "0x2024020513355820120853376761931824"
  ]
}
```

#### 3.2.3 响应 data（数组）

| 参数名 | 数据类型 | 参数说明 | 是否必填 | 示例 |
| --- | --- | --- | --- | --- |
| dataId | String | 数据 id，与入参一致 | Y | 0x2024020513355820299807677685586124 |
| timestamp | Long | 上链时间，单位秒 | Y | 1707111501 |
| blockNumber | Integer | 区块高度 | Y | 10 |
| dataDetails | String | 数据详情，上链的数据 | Y | "{\"a\":1}" |
| dataHash | String | 上链数据 hash 值 | Y | 0x3910d811...a2ecdd |
| chainId | Long | 链 id | Y | — |

#### 3.2.4 响应示例

```json
{
  "code": 200,
  "message": "成功",
  "data": [
    {
      "dataId": "0x2024020513355820299807677685586124",
      "timestamp": 1707111501,
      "blockNumber": 16108,
      "dataDetails": "{\"a\":1}",
      "dataHash": "0x3910d811cbc9b979debc92d9bd94dd8eae2eb99eae642c70d57d9f4991a2ecdd"
    },
    {
      "dataId": "0x2024020513355820120853376761931824",
      "timestamp": 1707111501,
      "blockNumber": 18011,
      "dataDetails": "{\"a\":1}",
      "dataHash": "0x3910d811cbc9b979debc92d9bd94dd8eae2eb99eae642c70d57d9f4991a2ecdd"
    }
  ]
}
```

> 注意：`timestamp` 为**秒级**时间戳，与请求头 `ts` 的毫秒级不同，不要混用。

---

### 3.3 数据上链

**接口描述**：单条存证溯源数据上链，支持三种加密模式（不加密 / 对称加密 / 代理重加密）。

| 项目 | 内容 |
| --- | --- |
| 请求地址 | `/luc/api/ledgertrace/upChain` |
| 请求方式 | POST |
| 协议类型 | http |
| 请求头 | 与 2.1 公共同一套，见 2.1 |

#### 3.3.1 请求体

| 参数名 | 数据类型 | 参数类型 | 是否必填 | 说明 | 示例 |
| --- | --- | --- | --- | --- | --- |
| uri | String | body | Y | 协议号（原文写作「协议 uyi」，为笔误） | 55834574851 |
| password | String | Body | Y | 用户登录密码 | AaCHANGE_ME |
| businessAddr | String | Body | Y | 业务地址 | zltc_Zj3VMGzgZj9ujks1moqwzk4MaeUEHza9y |
| data | String | Body | Y | 数据 | 见 3.3.2 |
| encryptFlag | Integer | Body | Y | 是否加密：`0` 不加密，`1` 对称加密，`2` 代理重加密；对称加密采用 AES 算法，代理重加密需自行将数据加密后传输 | 2 |
| key | String | Body | N | 对称加密的 key，不传系统会生成 key | — |
| dataId | String | body | N | 更新数据时必传 | — |

#### 3.3.2 加密模式说明

| encryptFlag | 含义 | data 字段内容 | 说明 |
| --- | --- | --- | --- |
| 0 | 不加密 | 明文 JSON 字符串 | 直接上链，仅在链上存证 |
| 1 | 对称加密（AES） | 密文 | key 可由调用方传入，不传则系统生成并在响应 `key` 中返回 |
| 2 | 代理重加密 | 重加密结构体（CipherText + Capsule） | 需调用方自行按 SDK 加密后传输，取数时通过 3.4 + SDK 解密 |

#### 3.3.3 请求示例（encryptFlag = 2，代理重加密）

```json
{
  "uri": "55834574851",
  "password": "AaCHANGE_ME",
  "businessAddr": "zltc_Zj3VMGzgZj9ujks1moqwzk4MaeUEHza9y",
  "data": "{\"CipherText\":\"d34d0abc2a48495acfb5a6b01d443a794c5db641e3ec6a5ca9c73669c53e86235ed83dcd060fad54a3\",\"Capsule\":{\"C\":\"56cefd60d7c87c000d58ef57fa73ba4d9c0dfa08c08a7331495c2e1da3f2bd5256cefd60d7c87c000d58ef57fa73ba4d9c0dfa08c08a7331495c2e1da3f2bd52\",\"E\":\"5e4b38b584ee338a1822f2726feb9788ff6abfafafd70a7ef7e7097111aa531e35f30c3963f95c4e1d2eae99c25f61fb25fccbfd9c83562d3a6d27c428ed195f\",\"S\":\"29180864b97d26c3470475137ad44af0fb413054fa338cdb83c78472fbebb3c7\",\"V\":\"ff0f7e2f44fd5bc7920e4b846bbe9c43e88b6959b56052515c4aad0f867461f405125051f4afc325eba619bcfd4e61f6c346a67a865526dc04d807baeec96061\"}}",
  "encryptFlag": 2
}
```

#### 3.3.4 响应 data

| 参数名 | 数据类型 | 参数说明 | 是否必填 | 示例 |
| --- | --- | --- | --- | --- |
| entityDataInfo | String | 数据详情，上链的数据 | Y | 与入参 data 一致 |
| hash | String | 上链数据 hash 值 | Y | 0xd3697a119445a35ab946d80fa2133e94c7eab30d03695561ac8d959b3383c913 |
| dataId | String | 数据 id，与入参一致 | Y | 0x20241028135034511026856669327475313 |
| account | String | 上链账户 | Y | zltc_jdYh4qrqEpnRqDB5ht89WJahGAZaDRrfQ |
| key | String | 对称加密 key | N | 未使用对称加密时为 null |

#### 3.3.5 响应示例

```json
{
  "code": 200,
  "message": "成功",
  "data": {
    "dataId": "0x20241028135034511026856669327475313",
    "hash": "0xd3697a119445a35ab946d80fa2133e94c7eab30d03695561ac8d959b3383c913",
    "account": "zltc_jdYh4qrqEpnRqDB5ht89WJahGAZaDRrfQ",
    "entityDataInfo": "{\"CipherText\":\"d34d0abc...fad54a3\",\"Capsule\":{\"C\":\"56cefd60...f2bd52\",\"E\":\"5e4b38b5...ed195f\",\"S\":\"29180864...ebb3c7\",\"V\":\"ff0f7e2f...ec96061\"}}",
    "key": null
  }
}
```

---

### 3.4 获取重加密数据

**接口描述**：获取重加密数据，需要使用对应的 SDK 去解密数据。

| 项目 | 内容 |
| --- | --- |
| 请求地址 | `/luc/api/ledgertrace/collectShards` |
| 请求方式 | POST |
| 协议类型 | http |
| 请求头 | 与 2.1 公共同一套，见 2.1 |

#### 3.4.1 请求体

| 参数名 | 数据类型 | 参数类型 | 是否必填 | 说明 | 示例 |
| --- | --- | --- | --- | --- | --- |
| dataId | String | body | Y | 查询时返回的 dataId 字段（须为 encryptFlag = 2 的代理重加密数据） | 0x20241025150552943495391581934681313 |
| hash | String | Body | Y | 数据 hash（即上链返回的 hash / 查询返回的 dataHash） | 0x37f3a8c96cf150bd505648e33b9c261ef5291961d9446cfffef5d8bfadd28a95 |

#### 3.4.2 请求示例

```json
{
  "dataId": "0x20241025150552943495391581934681313",
  "hash": "0x37f3a8c96cf150bd505648e33b9c261ef5291961d9446cfffef5d8bfadd28a95"
}
```

#### 3.4.3 响应 data

| 参数名 | 数据类型 | 参数说明 | 是否必填 | 示例 |
| --- | --- | --- | --- | --- |
| cfList | List\<String\> | 重加密碎片（每项为一个 JSON 字符串，含 `e_1`、`id`、`t`、`v_1`、`x_a` 字段） | Y | 见 3.4.4 |
| cipherText | String | 加密数据 | Y | 3b3470c869dc...d60dbb93d |
| creatorSubPublicKey | String | 创建者公钥 | Y | 4cd7e23cf77a...4fe23138 |

#### 3.4.4 响应示例

```json
{
  "code": 200,
  "message": "成功",
  "data": {
    "cfList": [
      "{\"e_1\":\"c0c5218813f8a2e4de31a76ab3df6a7b49a2ad5977bc77299da671f1f8ebc4133fab15e0a6c88cf347f11c7aa7b5e9a2ada09c133956290fce30517192581420\",\"id\":\"b9ef958405922e68cde7924d48795bf944815e57669fd60e06b3d01852aaca41\",\"t\":\"745354ae815d2ab8b8ceae58b5dd0b26ed25cdc66508f7637f57200306c69f51\",\"v_1\":\"0feedc7d6005fd09bdcbde39eadd76e667798668606021dd5274953df316c4c82328c72a32c61cd0c3d7392558088996beffdc89be51c9de47c8c48ebd939db0\",\"x_a\":\"2ed7d983a399472756993726ca864e08c13777ccfe3d80195e0fc1f2f9c53cf1d42dde408aa156b75953a8452378eb0bb2e3ddbef005c0bc61215a79ba974d62\"}",
      "{\"e_1\":\"72f4764cc287ef95e982cd11a882472c31dba4689294aa6fb570f35fa381b08c61767483cdb8383498c6419922257165afd453efdd3c0d3e959619acfdf728ba\",\"id\":\"381d8763f00ad0863baac0c0fa07f377746802fda3769dd03882afa7f594618\",\"t\":\"745354ae815d2ab8b8ceae58b5dd0b26ed25cdc66508f7637f57200306c69f51\",\"v_1\":\"4f2d74bb3fc8de6371165b71dd7ebe443866c44eb2d02ceeae463bf237d13bc2e5e9f8c999b68703addc44df039a5c7e996b6dbe6f80510e1b7efe39a75ceb0a\",\"x_a\":\"2ed7d983a399472756993726ca864e08c13777ccfe3d80195e0fc1f2f9c53cf1d42dde408aa156b75953a8452378eb0bb2e3ddbef005c0bc61215a79ba974d62\"}"
    ],
    "cipherText": "3b3470c869dc7c6aaf706c2763b3b9dd759e1f0efcb36a01196479dd510dea55bb04d8b5ccbe690aad60dbb93d",
    "creatorSubPublicKey": "4cd7e23cf77a4d39aff58e34cd3fd1a48a9fc1061b0f4d59c43cc33aa256362a3506b3a06834705d4d4590b88f2cf714d7dd24c1a2228ead2dbff7ae4fe23138"
  }
}
```

#### 3.4.5 解密流程

1. 调用本接口，拿到 `cfList`（重加密碎片）、`cipherText`（密文）、`creatorSubPublicKey`（创建者公钥）
2. 引入重加密 SDK（`reencrypt-1.0-SNAPSHOT.jar`，见第 4 章）
3. 使用 SDK 提供的重加密解密方法，以 `cfList` + `cipherText` + 接收方私钥 还原明文

---

### 3.5 合约调用

**接口描述**：调用链上智能合约方法。

| 项目 | 内容 |
| --- | --- |
| 请求地址 | `/luc/api/contract/execute` |
| 请求方式 | POST |
| 协议类型 | http |
| 请求头 | 与 2.1 公共同一套，见 2.1（其中 Content-Type 在原文中被折行显示为 `Content-Type`） |

#### 3.5.1 请求体

| 参数名 | 数据类型 | 参数类型 | 是否必填 | 说明 | 示例 |
| --- | --- | --- | --- | --- | --- |
| abi | String | body | Y | 合约 ABI | 见 3.5.2 |
| blockChainId | String | Body | Y | 链 id | hRHm6j |
| contractAddress | String | body | Y | 合约地址 | zltc_jdtmHgwRKC2DsKeqCLbtbL2KVSEDhsyj2 |
| language | String | Body | Y | 语言：`solidity`、`java`、`go` | solidity |
| method | String | body | Y | 调用的方法名 | save |
| password | String | body | Y | 密码（BaaS 登录密码） | AaCHANGE_ME |
| _arguments | List | body | Y | 合约的调用参数，需要严格按照参数的顺序填写 | ["222"] |

#### 3.5.2 请求示例

```json
{
  "blockChainId": "hRHm6j",
  "contractAddress": "zltc_jdtmHgwRKC2DsKeqCLbtbL2KVSEDhsyj2",
  "abi": "[{\"inputs\":[{\"internalType\":\"string\",\"name\":\"str\",\"type\":\"string\"}],\"name\":\"save\",\"outputs\":[{\"internalType\":\"bytes32\",\"name\":\"\",\"type\":\"bytes32\"}],\"stateMutability\":\"nonpayable\",\"type\":\"function\"},{\"inputs\":[{\"internalType\":\"bytes32\",\"name\":\"hash\",\"type\":\"bytes32\"}],\"name\":\"read\",\"outputs\":[{\"internalType\":\"string\",\"name\":\"\",\"type\":\"string\"}],\"stateMutability\":\"view\",\"type\":\"function\"},{\"inputs\":[{\"internalType\":\"bytes32\",\"name\":\"\",\"type\":\"bytes32\"}],\"name\":\"strMap\",\"outputs\":[{\"internalType\":\"string\",\"name\":\"\",\"type\":\"string\"}],\"stateMutability\":\"view\",\"type\":\"function\"}]",
  "method": "save",
  "_arguments": ["222"],
  "password": "AaCHANGE_ME",
  "language": "solidity"
}
```

#### 3.5.3 响应 data

| 参数名 | 数据类型 | 参数说明 | 是否必填 | 示例 |
| --- | --- | --- | --- | --- |
| hash | String | 上链 hash | Y | 0xb1e5f3a9a142f07613f641015d66b952cbf35c2f89a2994ce85c3f0c948e90a5 |
| blockNumber | String | 区块高度 | Y | 14181 |
| success | Boolean | 链上是否执行成功 | Y | true |
| contractRet | String | 合约执行结果 | Y | 0x044f3c45d5d9efb604d6aeadec5788f44a78b8909b12f50b5ffde658aafbc816 |
| jouleUsed | Double | 合约执行消耗 | N | 0 |

#### 3.5.4 响应示例

```json
{
  "code": 200,
  "message": "成功",
  "data": {
    "hash": "0xb1e5f3a9a142f07613f641015d66b952cbf35c2f89a2994ce85c3f0c948e90a5",
    "blockNumber": 14181,
    "success": true,
    "jouleUsed": 0,
    "contractRet": "0x044f3c45d5d9efb604d6aeadec5788f44a78b8909b12f50b5ffde658aafbc816"
  }
}
```

---

## 4 重加密 SDK

### 4.1 SDK 包

| 项目 | 内容 |
| --- | --- |
| 包名 | `reencrypt-1.0-SNAPSHOT.jar` |
| 语言 | Java（与 BaaS 2.3.8 配套） |
| 用途 | 代理重加密数据的加密与解密（配合 3.4 接口使用） |

### 4.2 使用文档

随包提供 `README.md`，包含 SDK 依赖引入、密钥生成、加密、重加密碎片解密等方法的调用说明，按 README 指引集成。

> 典型场景：数据上链时用 SDK 加密（`encryptFlag=2`）；取数时先调 3.4 获取碎片，再用 SDK 解密还原明文。

---

## 5 附录

### 5.1 关键字段速查

| 字段 | 出现位置 | 说明 |
| --- | --- | --- |
| nodeId | 请求头 | 形如 `ZLTC4:4`，链与节点标识 |
| devId | 请求头 | 开发者 id（链管理 → 网关管理） |
| ts | 请求头 | 毫秒时间戳，参与签名 |
| cipher | 请求头 | `HmacSHA256(devId + ts, secretKey)` 的小写 hex |
| uri | 请求体 | 协议号（链开发 → 协议管理） |
| password | 请求体 | BaaS 登录密码 |
| businessAddr | 请求体 | 业务地址（`zltc_` 前缀账户） |
| dataId | 请求体/响应 | `0x` 前缀数据 id，查询与取碎片的唯一凭据 |
| chainId / blockChainId | 请求体 | 链 id（数值型 / 字符串型，不同接口命名不同） |
| encryptFlag | 请求体 | 0 不加密 / 1 AES 对称加密 / 2 代理重加密 |
| dataHash / hash | 响应 | 上链数据 hash，取重加密数据时需回传 |

### 5.2 文档原文疑点（实现时需与中科晶格确认）

| 位置 | 原文情况 | 建议 |
| --- | --- | --- |
| 3.1.3 批量存证请求示例 | 示例中出现 `"businessId": 1`，而参数表定义的是 `businessAddr` | 以参数表 `businessAddr` 为准；示例字段疑为历史遗留 |
| 3.1.2 ChainDataVo.encryptFlag | 数据类型标为 `String`，说明为「只需传 0、1」 | 实际按整数 0/1 传，JSON 中为数字 |
| 3.3.1 请求体 `uri` 说明 | 写作「协议 uyi」 | 笔误，应为 `uri` |
| 3.2.1 chainId 示例 | 参数表示例为 `1`，请求示例中为 `4` | 以实际链 id（由 nodeId 解析）为准 |
| 各接口请求头小节编号 | 多处沿用「1.2.1 请求头」编号 | 属排版复制遗留，内容一致 |
| 3.5.3 blockNumber | 标为 `String`，示例为非引号包裹的数值 | 按数值处理，或做兼容解析 |
| 3.5 请求头 Content-Type | 原文折行显示为 `Content-\nType` | 正常为 `Content-Type: application/json` |
| 错误码 | 仅说明「200 成功，其他均失败」 | 未提供错误码枚举，需依赖 `message` 判断 |

### 5.3 接入检查清单

1. 从 BaaS 控制台获取 `devId`、`secretKey`，并确认 `nodeId`（`ZLTC{chainId}:{nodeId}`）
2. 实现 HmacSHA256 签名：`cipher = hex(HmacSHA256(devId + ts, secretKey))`，`ts` 用毫秒
3. 从「协议管理」取 `uri`，准备业务地址 `businessAddr` 与登录密码
4. 批量存证按 20-50 条一批投递；查询按 ≤1000 个 dataId 一批
5. 需要保护明文隐私时选用 `encryptFlag=1`（AES）或 `2`（代理重加密 + SDK）
6. 代理重加密数据按「3.3 上链 → 3.4 取碎片 → SDK 解密」闭环验证
