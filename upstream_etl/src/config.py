"""配置加载：.env 文件 + conf/upstream_etl.json。

优先级：进程环境变量 > .env.<JAC_ENV> > .env > JSON 默认值。
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger("upstream_etl.config")

ROOT_DIR = Path(__file__).resolve().parent.parent
CONF_PATH = ROOT_DIR / "conf" / "upstream_etl.json"


class ConfigError(RuntimeError):
    pass


def _parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        values[key] = val
    return values


def load_dotenv(root: Path = ROOT_DIR, env: str | None = None) -> list[str]:
    """加载 .env.<env> 与 .env，不覆盖已存在的环境变量。返回已加载文件列表。"""
    loaded: list[str] = []
    candidates: list[Path] = []
    if env:
        candidates.append(root / f".env.{env}")
    candidates.append(root / ".env")
    seen: set[Path] = set()
    for path in candidates:
        if path in seen or not path.is_file():
            continue
        seen.add(path)
        for key, val in _parse_env_file(path).items():
            if key not in os.environ:
                os.environ[key] = val
        loaded.append(path.name)
    return loaded


def _env(name: str, default: str | None = None) -> str | None:
    val = os.environ.get(name)
    if val is None or val == "":
        return default
    return val


class Config:
    def __init__(self, raw: dict[str, Any], dotenv_files: list[str] | None = None):
        self.raw = raw
        self.dotenv_files = dotenv_files or []
        self.schema = _sanitize_ident(_env("JAC_ETL_DB_SCHEMA", raw.get("schema", "jac_paint_agent")))
        mes_default = str(raw.get("mes_schema") or "jac_paint_mes")
        self.mes_schema = _sanitize_ident(
            _env("JAC_ETL_DB_MES_SCHEMA", _env("JAC_ETL_MES_SCHEMA", mes_default))
        )
        self.base_url = (_env("JAC_UPSTREAM_API_BASE_URL", "") or "").rstrip("/")

        http = raw.get("http", {})
        self.timeout_seconds = float(http.get("timeout_seconds", 30))
        self.max_retries = int(http.get("max_retries", 3))
        self.backoff_base = float(http.get("backoff_base", 0.5))
        self.backoff_max = float(http.get("backoff_max", 5.0))

        sync = dict(raw.get("sync", {}))
        self.overlap_minutes = int(_env("JAC_UPSTREAM_OVERLAP_MINUTES", str(sync.get("overlap_minutes", 5))))
        self.initial_backfill_days = int(
            _env("JAC_UPSTREAM_INITIAL_BACKFILL_DAYS", str(sync.get("initial_backfill_days", 1)))
        )
        self.insert_chunk_size = int(sync.get("insert_chunk_size", 200))
        self.max_error_len = int(sync.get("max_error_len", 900))

        self.apis: list[dict[str, Any]] = list(raw.get("apis", []))
        self._api_map = {a["key"]: a for a in self.apis}

    def api(self, key: str) -> dict[str, Any]:
        if key not in self._api_map:
            raise ConfigError(f"未知接口 key={key}")
        return self._api_map[key]

    def token_for(self, api: dict[str, Any]) -> str:
        # 优先按接口单独配置 token，其次使用分组 token
        per_api = f"JAC_UPSTREAM_TOKEN_{api['key'].upper()}"
        val = _env(per_api)
        if val:
            return val
        group_env = api.get("token_env", "")
        val = _env(group_env) if group_env else None
        if not val:
            raise ConfigError(f"缺少鉴权码：请配置环境变量 {per_api} 或 {group_env}")
        return val

    def db_params(self) -> dict[str, Any]:
        host = _env("JAC_ETL_DB_HOST")
        user = _env("JAC_ETL_DB_USER")
        dbname = _env("JAC_ETL_DB_NAME")
        missing = [k for k, v in (("JAC_ETL_DB_HOST", host), ("JAC_ETL_DB_USER", user), ("JAC_ETL_DB_NAME", dbname)) if not v]
        if missing:
            logger.error("[配置] 缺少数据库连接环境变量：%s", ", ".join(missing))
            raise ConfigError("缺少数据库连接环境变量：" + ", ".join(missing))
        params = {
            "host": host,
            "port": int(_env("JAC_ETL_DB_PORT", "8000")),
            "user": user,
            "password": _env("JAC_ETL_DB_PASSWORD", "") or "",
            "dbname": dbname,
            "schema": self.schema,
            "sslmode": _env("JAC_ETL_DB_SSLMODE"),
        }
        logger.info(
            "[配置] DB参数 host=%s port=%s user=%s dbname=%s schema=%s sslmode=%s",
            params["host"], params["port"], params["user"], params["dbname"],
            params["schema"], params["sslmode"] or "(未指定)",
        )
        return params

    def validate(self) -> None:
        if not self.apis:
            raise ConfigError(f"{CONF_PATH} 未配置 apis")
        for api in self.apis:
            for field in ("key", "path", "table", "body_style", "resp_style", "time_format"):
                if not api.get(field):
                    raise ConfigError(f"接口配置缺少字段 {field}: {api}")
        logger.info(
            "[配置] 校验通过 接口数=%d keys=%s",
            len(self.apis), [a["key"] for a in self.apis],
        )


def _sanitize_ident(name: str) -> str:
    if not name or not all(c.isalnum() or c == "_" for c in name):
        raise ConfigError(f"非法标识符：{name!r}")
    return name


def load_config(env: str | None = None, conf_path: Path = CONF_PATH) -> Config:
    """加载配置；env 用于选择 .env.<env>（也可通过 JAC_ENV 指定）。"""
    env = env or os.environ.get("JAC_ENV")
    dotenv_files = load_dotenv(ROOT_DIR, env)
    if not conf_path.is_file():
        raise ConfigError(f"配置文件不存在：{conf_path}")
    raw = json.loads(conf_path.read_text(encoding="utf-8"))
    cfg = Config(raw, dotenv_files)
    logger.info(
        "[配置] 加载 conf=%s env=%s dotenv=%s schema=%s base_url=%s overlap_minutes=%d backfill_days=%d 接口数=%d",
        conf_path, env or "(默认)", dotenv_files, cfg.schema,
        cfg.base_url or "(未配置)", cfg.overlap_minutes, cfg.initial_backfill_days, len(cfg.apis),
    )
    cfg.validate()
    return cfg
