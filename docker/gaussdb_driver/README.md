# GaussDB 官方 Python 驱动（离线内置）

生产环境**纯内网、禁止连外网**，`pip install psycopg2-binary` 装的是上游 libpq，
连不上 GaussDB（服务端强制 SHA256 口令校验、并使用自有协议扩展）。因此镜像里内置
华为随云数据库下发的驱动包。

## 来源

```
python_driver.tar.gz                                    ← 从 ManageOne 控制台下载的原始包
└── Kylinv10_arm_64/GaussDB-Kernel_507.0.0.B071_Python_ARM_Py3.11_Centralized.tar.gz
    └── GaussDB-Kernel_507.0.0_Euler_64bit_Python.tar.gz
        ├── psycopg2/   psycopg2 库文件（含 _psycopg.so）
        └── lib/        libpq.so.5.5 及其依赖（krb5 等）
```

目录结构（已解压、已按架构分好，构建时按 `TARGETARCH` 只拷对应一份）：

```
docker/gaussdb_driver/
├── aarch64/           麒麟 V10 ARM64（Py3.11，来自 Kylinv10_arm_64）
│   ├── psycopg2/
│   └── lib/
└── x86_64/            x86_64（Py3.11，来自 Kylinv10_X86_64）
    ├── psycopg2/
    └── lib/
```

## 两处人工调整（升级驱动时**必须重做**）

1. **删掉厂商自带的 `lib/libstdc++.so.6`。**
   容器基础镜像是 Debian 12（GCC 12 的 libstdc++）。若把厂商那份（较旧）放进
   `LD_LIBRARY_PATH` 首位，它会**全局**遮蔽系统库，numpy / scipy 等可能因为缺少
   新版 `GLIBCXX_*` 符号而导入失败。系统自带的向后兼容旧符号，所以只保留系统的。

2. **补一个 `lib/libpq.so.5` 软链指向 `libpq.so.5.5`。**
   驱动的 `NEEDED` 直接写的是 `libpq.so.5.5`（不是标准 SONAME `libpq.so.5`），
   两个名字都给上，避免不同 dlopen 路径下的差异。

## 运行时如何生效（见 `docker/Dockerfile`）

```
/opt/gaussdb/psycopg2   ← PYTHONPATH=/opt/gaussdb  →  import psycopg2
/opt/gaussdb/lib        ← LD_LIBRARY_PATH          →  libpq.so.5.5
```

> 刻意**不用** `pip install` 随包的 `.whl`：whl 会把库散到 `site-packages`，
> 版本升级/排障都不直观。按华为手册平铺成两个目录后，`ldd` 一眼就能看出
> 到底加载的是内置的 libpq 还是系统的。

## 升级步骤

1. 从控制台下载新版本 `GaussDB-Kernel_*_Python_*_Py3.11*.tar.gz`；
2. 解两次包（外层 + 内层 `GaussDB-Kernel_*_Euler_64bit_Python.tar.gz`）；
3. 覆盖 `aarch64/`、`x86_64/` 下的 `psycopg2/` 与 `lib/`；
4. 重做上面两处调整（删 `libstdc++.so.6`、建 `libpq.so.5` 软链）；
5. 重建镜像 —— `01_build_image.sh` 的自检会打印 `psycopg2.__version__`
   并断言 `ldd` 解析到 `/opt/gaussdb/lib`。
