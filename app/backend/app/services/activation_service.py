"""技能生效层：把「已安装」落成 Agent 运行时真正能读到的目录。

两层职责必须分清
----------------
    installations 表  = 订购关系（谁订了哪个）——市场层的账本
    生效目录          = 落地产物（运行时读的文件）——运行层的入口

安装只写账本的话，技能对 Agent 不可见；本服务补的就是这一步。
安装 / 卸载 / 批量操作都会调用这里，做到「装了就生效、卸了就消失」。

目录结构（按用户隔离，避免多用户互相覆盖）
-----------------------------------------
    <ACTIVATION_ROOT>/
      <user_id>/
        ACTIVE_SKILLS.json        索引：当前生效清单（运行时先读这个）
        <slug>/
          SKILL.md                运行时读的说明书
          skill.json              指标与工艺窗口
          manifest.json           指回源目录 + 激活元信息

安全约束
-------
1. slug 必须匹配 ^[a-z0-9][a-z0-9-]{0,119}$，杜绝 ../ 之类注入；
2. 所有落盘路径在写入前都做一次「解析后仍位于 root 之内」的校验；
3. root 不允许指向磁盘根目录，也不允许落在技能源目录内部（防止自己吃自己）。
"""
from __future__ import annotations

import json
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from sqlalchemy.orm import Session

from app.core.config import BACKEND_ROOT, settings
from app.core.errors import ActivationError, InvalidPathError
from app.core.logging import get_logger
from app.repositories import AppSettingRepository

logger = get_logger("skillhub.activation")

KEY_ROOT = "activation_root"
KEY_MODE = "activation_mode"

MODES = ("copy", "symlink")
INDEX_NAME = "ACTIVE_SKILLS.json"
MANIFEST_NAME = "manifest.json"

# 物化哪些文件：说明书给 Agent 看，manifest 给审计看
MATERIALIZE = ("SKILL.md", "skill.json")

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9\-]{0,119}$")


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _best_effort(operation: str, fn, *args, **kwargs):
    """执行清理动作，任何失败都降级为日志，绝不向上抛。

    为什么要捕获 BaseException 而不只是 Exception：
    某些宿主环境（如带批量删除保护的沙箱/IDE 运行时）会在删除文件数超限时
    抛出 SystemExit —— 它继承自 BaseException 而非 Exception。清理失败只是
    "磁盘上多留几个文件"，但漏接 SystemExit 会把整个服务进程带走。
    唯一重新抛出的是中断类信号，那本来就应该停止进程。
    """
    try:
        return fn(*args, **kwargs)
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException as exc:  # noqa: BLE001 - 清理是尽力而为，失败不能拖垮请求
        logger.error(
            "生效目录清理失败，已降级处理",
            extra={
                "extra_fields": {
                    "operation": operation,
                    "reason": f"{type(exc).__name__}: {exc}",
                }
            },
        )
        return None


class ActivationService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.config = AppSettingRepository(db)

    # ── 配置读取（运行时覆盖 > .env 默认） ────────────────────────────────
    def current_root(self) -> tuple[Path, str]:
        override = self.config.get(KEY_ROOT)
        raw = override or settings.activation_root
        source = "runtime" if override else "env"
        return self._normalize_root(raw), source

    def current_mode(self) -> tuple[str, str]:
        override = self.config.get(KEY_MODE)
        raw = (override or settings.activation_mode or "copy").strip().lower()
        if raw not in MODES:
            raw = "copy"
        return raw, ("runtime" if override else "env")

    def update_config(self, *, root: str | None, mode: str | None) -> None:
        """更新生效目录配置。root 传空串表示「清空覆盖、回落 .env 默认值」。"""
        if mode is not None:
            low = mode.strip().lower()
            if low not in MODES:
                raise InvalidPathError(f"生效模式仅支持 {' / '.join(MODES)}")
            self.config.set(KEY_MODE, low)

        if root is not None:
            raw = root.strip()
            if not raw:
                self.config.delete(KEY_ROOT)
            else:
                path = self._normalize_root(raw)
                self._assert_root_usable(path)
                try:
                    path.mkdir(parents=True, exist_ok=True)
                except OSError as exc:
                    raise InvalidPathError(f"生效目录无法创建：{path}（{exc.strerror or exc}）") from exc
                self.config.set(KEY_ROOT, str(path))
                logger.info("生效目录已更新", extra={"extra_fields": {"root": str(path)}})

        self.db.commit()

    # ── 生效 / 失效 ──────────────────────────────────────────────────────
    def activate(self, *, user_id: int, skill: Any) -> dict[str, Any]:
        """把单个技能物化到生效目录，并刷新索引。"""
        root, _ = self.current_root()
        entry = self._materialize(user_id=user_id, skill=skill, root=root)
        self._write_index(user_id, root)
        logger.info(
            "技能已生效",
            extra={
                "extra_fields": {
                    "user_id": user_id,
                    "slug": entry["slug"],
                    "mode": entry["mode"],
                    "path": entry["path"],
                }
            },
        )
        return entry

    def deactivate(self, *, user_id: int, slug: str) -> dict[str, Any]:
        """删除该技能在本人生效目录中的落地产物。"""
        root, _ = self.current_root()
        safe = self._safe_slug(slug)
        target = self._user_dir(root, user_id) / safe
        self._assert_inside(target, root)

        existed = target.exists()
        if existed:
            _best_effort("deactivate", shutil.rmtree, target, ignore_errors=True)
        gone = not target.exists()
        self._write_index(user_id, root)
        logger.info(
            "技能已失效",
            extra={
                "extra_fields": {
                    "user_id": user_id,
                    "slug": safe,
                    "existed": existed,
                    "cleaned": gone,
                }
            },
        )
        return {"ok": gone, "slug": safe, "deactivated": existed and gone}

    def sync(self, *, user_id: int, skills: Iterable[Any]) -> dict[str, Any]:
        """按给定的技能清单把生效目录拉到一致状态（多则删、少则补）。"""
        root, _ = self.current_root()
        udir = self._user_dir(root, user_id)
        udir.mkdir(parents=True, exist_ok=True)

        wanted: dict[str, Any] = {}
        for s in skills:
            try:
                wanted[self._safe_slug(s.slug)] = s
            except InvalidPathError:
                logger.warning("跳过非法 slug", extra={"extra_fields": {"slug": getattr(s, "slug", "")}})

        removed = 0
        for child in list(udir.iterdir()):
            if child.is_dir() and child.name not in wanted:
                _best_effort("sync-remove", shutil.rmtree, child, ignore_errors=True)
                if not child.exists():
                    removed += 1

        warnings: list[str] = []
        for slug, s in wanted.items():
            try:
                entry = self._materialize(user_id=user_id, skill=s, root=root)
                warnings.extend(entry.get("warnings", []))
            except (ActivationError, InvalidPathError, OSError) as exc:
                warnings.append(f"{slug}: {exc}")

        entries = self._write_index(user_id, root)
        logger.info(
            "生效目录已同步",
            extra={
                "extra_fields": {
                    "user_id": user_id,
                    "synced": len(wanted),
                    "removed": removed,
                    "active": len(entries),
                }
            },
        )
        return {
            "ok": True,
            "synced": len(wanted),
            "removed": removed,
            "active_count": len(entries),
            "root": str(root),
            "mode": self.current_mode()[0],
            "warnings": sorted(set(warnings)),
        }

    def purge(self, *, user_id: int) -> dict[str, Any]:
        """清空本人在当前生效目录下的所有产物（整个用户子目录）。

        返回 {removed, ok}：ok=False 表示删除被运行环境拦下（例如宿主的安全删除策略
        对单次批量删除设了上限）。此时安装记录依然完好，不会影响功能。
        """
        root, _ = self.current_root()
        return self.purge_at(root, user_id)

    def purge_at(self, root: Path, user_id: int) -> dict[str, Any]:
        """清空指定根目录下的本人物化产物。切换生效目录时用它清理旧位置。

        实现上刻意保持「一次 rmtree」，不做并发、不做分批。实测结论：
        在某些沙箱化运行环境里，单次文件删除要走一次 IPC 往返（约 40ms），
        因此清 55 个技能（165 个文件 + 55 个目录）要 10s 量级 —— 这是环境的
        删除成本，与「一次删还是分批删」无关（两者实测都是 ~11s）。
        正常磁盘上这一步是 0.1s 量级，不值得为特定环境额外加复杂度。
        """
        udir = self._user_dir(root, user_id)
        self._assert_inside(udir, root)
        if not udir.exists():
            return {"ok": True, "removed": 0}

        count = sum(1 for c in udir.iterdir() if c.is_dir())
        _best_effort("purge", shutil.rmtree, udir, ignore_errors=True)

        gone = not udir.exists()
        if gone:
            logger.info(
                "生效目录已清空",
                extra={"extra_fields": {"user_id": user_id, "removed": count}},
            )
        else:
            logger.warning(
                "生效目录未能完全清空（可能被宿主删除策略拦截）",
                extra={"extra_fields": {"user_id": user_id, "path": str(udir)}},
            )
        return {"ok": gone, "removed": count if gone else 0}

    def status(self, *, user_id: int) -> dict[str, Any]:
        """只读：当前配置 + 已生效清单。GET 接口专用，绝不写盘。"""
        root, root_source = self.current_root()
        mode, mode_source = self.current_mode()
        udir = self._user_dir(root, user_id)
        entries = self._scan_entries(root, user_id)

        warnings: list[str] = []
        if not root.is_dir():
            warnings.append(f"生效目录尚不存在，安装首个技能时会自动创建：{root}")
        elif not udir.is_dir():
            warnings.append("你还没有已生效的技能，安装后这里会出现对应子目录")

        return {
            "root": str(root),
            "mode": mode,
            "root_source": root_source,
            "mode_source": mode_source,
            "root_exists": root.is_dir(),
            "user_dir": str(udir),
            "active_count": len(entries),
            "skills": entries,
            "warnings": warnings,
        }

    # ── 内部实现 ────────────────────────────────────────────────────────
    def _materialize(self, *, user_id: int, skill: Any, root: Path) -> dict[str, Any]:
        slug = self._safe_slug(skill.slug)
        target = self._user_dir(root, user_id) / slug
        self._assert_inside(target, root)

        source_raw = getattr(skill, "source_path", "") or ""
        source = Path(source_raw).resolve() if source_raw else None
        warnings: list[str] = []
        mode, _ = self.current_mode()
        used_mode = mode

        if source is None or not source.is_dir():
            warnings.append(f"源目录不可用，只写了占位记录：{source_raw or '(空)'}")
        else:
            target.mkdir(parents=True, exist_ok=True)
            for name in MATERIALIZE:
                src_file = source / name
                if not src_file.is_file():
                    warnings.append(f"源目录缺少 {name}")
                    continue
                used_mode = self._link_or_copy(src_file, target / name, mode, warnings)

        target.mkdir(parents=True, exist_ok=True)
        manifest = {
            "slug": slug,
            "display_name": getattr(skill, "display_name", "") or slug,
            "category": getattr(skill, "category", ""),
            "priority": getattr(skill, "priority", ""),
            "user_id": user_id,
            "source_path": str(source) if source else source_raw,
            "target_path": str(target),
            "mode": used_mode,
            "activated_at": _utcnow_iso(),
        }
        (target / MANIFEST_NAME).write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        return {
            "ok": True,
            "slug": slug,
            "display_name": manifest["display_name"],
            "path": str(target),
            "source_path": manifest["source_path"],
            "mode": used_mode,
            "activated_at": manifest["activated_at"],
            "warnings": warnings,
        }

    @staticmethod
    def _link_or_copy(src: Path, dst: Path, mode: str, warnings: list[str]) -> str:
        """返回实际使用的模式。symlink 失败（Windows 无权限/无开发者模式）自动降级 copy。"""
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.is_symlink() or dst.is_file():
            _best_effort("relink-file", dst.unlink, True)
        elif dst.is_dir():
            _best_effort("relink-dir", shutil.rmtree, dst, ignore_errors=True)

        if mode == "symlink":
            try:
                os.symlink(src, dst)
                return "symlink"
            except (OSError, NotImplementedError) as exc:
                warnings.append(
                    f"symlink 不可用（{type(exc).__name__}），已自动降级为 copy"
                )
        shutil.copy2(src, dst)
        return "copy"

    def _scan_entries(self, root: Path, user_id: int) -> list[dict[str, Any]]:
        """扫描生效目录，构造清单。只读，不落盘。"""
        udir = self._user_dir(root, user_id)
        if not udir.is_dir():
            return []
        entries: list[dict[str, Any]] = []
        for child in sorted(udir.iterdir(), key=lambda p: p.name):
            if not child.is_dir() or child.name.startswith("."):
                continue
            manifest = child / MANIFEST_NAME
            data: dict[str, Any] = {}
            if manifest.is_file():
                try:
                    data = json.loads(manifest.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    data = {}
            entries.append(
                {
                    "slug": data.get("slug") or child.name,
                    "display_name": data.get("display_name", ""),
                    "path": str(child),
                    "source_path": data.get("source_path", ""),
                    "mode": data.get("mode", ""),
                    "activated_at": data.get("activated_at", ""),
                    "files": sorted(p.name for p in child.iterdir() if p.is_file()),
                }
            )
        return entries

    def _write_index(self, user_id: int, root: Path) -> list[dict[str, Any]]:
        entries = self._scan_entries(root, user_id)
        udir = self._user_dir(root, user_id)
        udir.mkdir(parents=True, exist_ok=True)
        index = {
            "user_id": user_id,
            "generated_at": _utcnow_iso(),
            "count": len(entries),
            "skills": entries,
        }
        (udir / INDEX_NAME).write_text(
            json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return entries

    # ── 路径安全 ────────────────────────────────────────────────────────
    @staticmethod
    def _normalize_root(raw: str) -> Path:
        p = Path(raw).expanduser()
        if not p.is_absolute():
            p = BACKEND_ROOT / p
        return p.resolve()

    @staticmethod
    def _assert_root_usable(path: Path) -> None:
        if path == path.parent:
            raise InvalidPathError("生效目录不能是磁盘根目录")
        try:
            skills_root = settings.skills_root_path.resolve()
        except OSError:  # pragma: no cover - 仅在根目录异常时触发
            skills_root = None
        if skills_root and (path == skills_root or skills_root in path.parents):
            raise InvalidPathError("生效目录不能位于技能源目录内部")
        if path.exists() and not path.is_dir():
            raise InvalidPathError(f"生效目录已存在同名文件，请换一个路径：{path}")

    @staticmethod
    def _safe_slug(slug: str) -> str:
        s = (slug or "").strip()
        if not _SLUG_RE.match(s):
            raise InvalidPathError(f"技能标识不合法：{slug!r}")
        return s

    @staticmethod
    def _user_dir(root: Path, user_id: int) -> Path:
        if not isinstance(user_id, int) or user_id <= 0:
            raise InvalidPathError("用户标识不合法")
        return root / str(user_id)

    @staticmethod
    def _assert_inside(path: Path, root: Path) -> None:
        """解析符号链接后再比较，确保目标确实落在 root 之内。"""
        try:
            path.resolve().relative_to(root.resolve())
        except ValueError as exc:
            raise InvalidPathError("路径越界，已拒绝该操作") from exc
