"""上游 HTTP POST 接口客户端：鉴权头、重试退避、分页抓取。"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Callable

logger = logging.getLogger("upstream_etl.client")


class UpstreamHttpError(RuntimeError):
    pass


def _clip(text: Any, limit: int = 300) -> str:
    s = str(text)
    return s if len(s) <= limit else s[:limit] + "..."


def _json_clip(value: Any, limit: int = 600) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except Exception:
        text = str(value)
    return text if len(text) <= limit else text[:limit] + "..."


class UpstreamClient:
    def __init__(
        self,
        *,
        base_url: str,
        timeout_seconds: float = 30.0,
        max_retries: int = 3,
        backoff_base: float = 0.5,
        backoff_max: float = 5.0,
        post_func: Callable[..., Any] | None = None,
        sleep_func: Callable[[float], None] | None = None,
    ):
        self.base_url = (base_url or "").rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.backoff_max = backoff_max
        self._post = post_func
        self._sleep = sleep_func or time.sleep

    def _do_post(self, url: str, payload: dict[str, Any], headers: dict[str, str]):
        if self._post is not None:
            return self._post(url, json=payload, headers=headers, timeout=self.timeout_seconds)
        import httpx

        return httpx.post(url, json=payload, headers=headers, timeout=self.timeout_seconds)

    def post_json(self, path: str, token: str, payload: dict[str, Any], api_key: str = "") -> dict[str, Any]:
        """POST JSON，返回解析后的响应体；超时/连接错误/5xx 时指数退避重试。"""
        url = self.base_url + path
        headers = {
            "Authorization": token,
            "Content-Type": "application/json",
        }
        attempts = max(1, self.max_retries + 1)
        last_err: Exception | None = None
        logger.info("[上游请求] api=%s url=%s auth=%s payload=%s", api_key, url, "有" if token else "无", _json_clip(payload, 400))
        for attempt in range(1, attempts + 1):
            started = time.monotonic()
            try:
                resp = self._do_post(url, payload, headers)
                elapsed_ms = (time.monotonic() - started) * 1000
                status = getattr(resp, "status_code", 0)
                logger.info(
                    "[上游HTTP] api=%s attempt=%d/%d status=%s elapsed_ms=%.1f",
                    api_key, attempt, attempts, status, elapsed_ms,
                )
                if status >= 500 or status == 429:
                    last_err = UpstreamHttpError(f"HTTP {status}: {_clip(getattr(resp, 'text', ''))}")
                elif status >= 400:
                    raise UpstreamHttpError(f"HTTP {status}: {_clip(getattr(resp, 'text', ''))}")
                else:
                    body = resp.json()
                    if not isinstance(body, dict):
                        raise UpstreamHttpError(f"响应不是 JSON 对象：{_clip(body)}")
                    logger.info(
                        "[上游响应] api=%s status=%s elapsed_ms=%.1f body_keys=%s code=%r msg=%r totalCount=%r",
                        api_key, status, elapsed_ms, list(body.keys()), body.get("code"),
                        body.get("message") or body.get("msg"), body.get("totalCount"),
                    )
                    return body
            except UpstreamHttpError:
                raise
            except Exception as exc:  # 连接/超时/JSON 解析异常
                last_err = exc
                retryable = _is_retryable(exc)
                logger.info(
                    "[上游HTTP] api=%s attempt=%d/%d error=%s retryable=%s",
                    api_key, attempt, attempts, _clip(exc), retryable,
                )
                if not retryable:
                    raise UpstreamHttpError(f"请求失败：{_clip(exc)}") from exc

            if attempt < attempts:
                delay = min(self.backoff_max, self.backoff_base * (2 ** (attempt - 1)))
                logger.info("[上游HTTP] api=%s 等待 %.2fs 后重试", api_key, delay)
                self._sleep(delay)

        raise UpstreamHttpError(f"重试 {attempts} 次后仍失败：{_clip(last_err)}")

    def fetch_pages(
        self,
        api: dict[str, Any],
        token: str,
        start_str: str,
        end_str: str,
        on_page: Callable[[int, list[dict[str, Any]]], None],
        *,
        page_size: int | None = None,
        max_pages: int = 500,
    ) -> tuple[int, int]:
        """分页拉取直到空页 / 达到 totalCount / max_pages 保护。返回 (页数, 拉取条数)。"""
        size = int(page_size or api.get("page_size") or 100)
        body_style = api.get("body_style", "pageSize")
        resp_style = api.get("resp_style", "rows")
        key = api["key"]

        page = 1
        pages = 0
        fetched = 0
        total: int | None = None

        while page <= max_pages:
            payload: dict[str, Any] = {"start_time": start_str, "end_time": end_str}
            if body_style == "page_size":
                payload["page"] = page
                payload["page_size"] = size
            else:
                payload["page"] = page
                payload["pageSize"] = size

            body = self.post_json(api["path"], token, payload, api_key=key)
            code = body.get("code")
            if code != 200 and str(code) != "200":
                msg = body.get("message") or body.get("msg") or ""
                raise UpstreamHttpError(f"接口返回 code={code} {_clip(msg)}")

            rows = _extract_rows(body, resp_style)
            if rows is None:
                raise UpstreamHttpError(f"响应结构不符合 {resp_style}：{_clip(body)}")
            total_raw = body.get("totalCount")
            try:
                total = int(total_raw) if total_raw is not None else None
            except (TypeError, ValueError):
                total = None

            pages += 1
            fetched += len(rows)
            logger.info(
                "[上游分页] api=%s page=%d page_size=%s rows=%d totalCount=%s fetched=%d",
                key, page, size, len(rows), total_raw, fetched,
            )
            if page == 1:
                if rows:
                    logger.info(
                        "[上游字段] api=%s 首页记录字段=%s 示例记录=%s",
                        key, sorted(str(k) for k in rows[0].keys()), _json_clip(rows[0], 600),
                    )
                else:
                    logger.warning(
                        "[上游字段] api=%s 首页无数据 rows=0 body=%s",
                        key, _json_clip(body, 500),
                    )
            on_page(page, rows)

            if not rows:
                break
            if total is not None and fetched >= total:
                break
            if total is None and len(rows) < size:
                break
            page += 1
        else:
            logger.warning("[上游HTTP] api=%s 达到 max_pages=%d 保护上限，结束分页 fetched=%d", key, max_pages, fetched)

        logger.info("[上游完成] api=%s pages=%d fetched=%d", key, pages, fetched)
        return pages, fetched


def _extract_rows(body: dict[str, Any], resp_style: str) -> list[dict[str, Any]] | None:
    if resp_style == "rows":
        data = body.get("data")
        if isinstance(data, dict) and isinstance(data.get("rows"), list):
            return [r for r in data["rows"] if isinstance(r, dict)]
        # 部分接口 data 可能直接是列表
        if isinstance(data, list):
            return [r for r in data if isinstance(r, dict)]
        return None
    if resp_style == "list":
        data = body.get("data")
        if isinstance(data, list):
            return [r for r in data if isinstance(r, dict)]
        if isinstance(data, dict) and isinstance(data.get("rows"), list):
            return [r for r in data["rows"] if isinstance(r, dict)]
        return None
    return None


def _is_retryable(exc: Exception) -> bool:
    name = type(exc).__name__
    if name in ("TimeoutException", "ConnectError", "TransportError", "ReadError", "NetworkError",
                "ConnectionError", "Timeout", "ReadTimeout", "ConnectTimeout"):
        return True
    mod = type(exc).__module__ or ""
    return mod.startswith("httpx") or mod.startswith("httpcore") or isinstance(exc, OSError)
