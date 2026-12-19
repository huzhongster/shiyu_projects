import json
import logging
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Optional, Tuple, List

import numpy as np

logger = logging.getLogger(__name__)

# ==============================
# 本地 SQLite 连接上下文管理器
# ==============================

@contextmanager
def _safe_write_connection(db_path: Path):
    """写连接上下文管理器，自动提交/回滚"""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def _safe_read_connection(db_path: Path):
    """读连接上下文管理器"""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


# ==============================
# DocumentChunkManager（管理 document_chunks.db）
# ==============================
class DocumentChunkManager:
  def __init__(self, db_path: str):
    self.db_path = Path(db_path) / "vectors.db"
    self._init_db()

  def _init_db(self):
    with _safe_write_connection(self.db_path) as conn:
      conn.execute("""
        CREATE TABLE IF NOT EXISTS document_chunks (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          file_path TEXT NOT NULL,
          file_handle_id TEXT NOT NULL,  -- 即 task_id
          chunk_index INTEGER NOT NULL,
          content TEXT NOT NULL,
          embedding BLOB NOT NULL,
          metadata BLOB,
          created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
      """)
      conn.execute("CREATE INDEX IF NOT EXISTS idx_handle_id ON document_chunks(file_handle_id);")

  def add_chunk(
    self,
    file_path: str,
    file_handle_id: str,
    chunk_index: int,
    content: str,
    embedding: np.ndarray,
    metadata: Optional[dict[str, Any]] = None
  ) -> int:
    with _safe_write_connection(self.db_path) as conn:
      cursor = conn.cursor()
      embedding_blob = embedding.astype(np.float32).tobytes() if isinstance(embedding, np.ndarray) else embedding
      cursor.execute(
        """
        INSERT INTO document_chunks (file_path, file_handle_id, chunk_index, content, embedding, metadata)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (file_path, file_handle_id, chunk_index, content, embedding_blob,
         json.dumps(metadata, ensure_ascii=False) if metadata else None)
      )
      return cursor.lastrowid

  def delete_by_file(self, file_path: str) -> int:
    with _safe_write_connection(self.db_path) as conn:
      cursor = conn.cursor()
      cursor.execute("DELETE FROM document_chunks WHERE file_path = ?", (file_path,))
      return cursor.rowcount

  def load_from_sqlite_and_build_index(self):
    """
    从 SQLite 的 document_chunks 表加载数据，并构建用于检索的 meta_list 和 vectors_matrix。
    假设向量存储在 metadata 字段的 JSON 中，键为 'embedding'。

    Args:

    Returns:
        Tuple[List[Dict], np.ndarray]: (meta_list, vectors_matrix)
            - meta 包含: {
                  "id", "file_path", "file_handle_id", "chunk_index",
                  "content", "metadata", "created_at"
              }
            - vectors_matrix: shape (N, d), L2-normalized, dtype=np.float32
    """
    with _safe_read_connection(self.db_path) as conn:
      cursor = conn.cursor()

      # 查询所有字段
      cursor.execute("SELECT id, file_path, file_handle_id, chunk_index, content, embedding, metadata, created_at FROM document_chunks")

      meta_list = []
      vectors = []
      total_rows = 0
      skipped_rows = 0

      for row in cursor.fetchall():
        total_rows += 1
        logger.debug(f"Processing row: {row}")
        id_, file_path, file_handle_id, chunk_index, content, embedding_str, metadata_str, created_at = row

        try:
          metadata = json.loads(metadata_str) if metadata_str else {}
        except (json.JSONDecodeError, TypeError) as e:
          logger.warning(f"ID={id_} 的 metadata 无法解析，跳过。错误: {e}")
          skipped_rows += 1
          continue

        # 从 metadata 中提取 embedding
        # if "embedding" not in metadata:
        #    logger.warning(f"ID={id_} 的 metadata 中缺少 'embedding' 字段，跳过")
        #    continue

        # 从 BLOB 字段反序列化 numpy 向量
        if embedding_str and isinstance(embedding_str, bytes):
          try:
            vector = np.frombuffer(embedding_str, dtype=np.float32)
          except Exception as e:
            logger.warning(f"ID={id_} 的 embedding BLOB 解析失败，跳过。错误: {e}")
            skipped_rows += 1
            continue
        elif embedding_str and isinstance(embedding_str, str):
          # 兼容旧数据（JSON字符串格式）
          try:
            vector_list = json.loads(embedding_str)
            vector = np.array(vector_list, dtype=np.float32)
          except (json.JSONDecodeError, TypeError) as e:
            logger.warning(f"ID={id_} 的 embedding 字符串解析失败，跳过。错误: {e}")
            skipped_rows += 1
            continue
        else:
          logger.warning(f"ID={id_} 的 embedding 为空，跳过")
          skipped_rows += 1
          continue

        if not isinstance(vector, np.ndarray) or len(vector) == 0:
          logger.warning(f"ID={id_} 的 embedding 格式无效，跳过")
          skipped_rows += 1
          continue

        # 构建 meta（保留原始信息）
        meta = {
          "id": id_,
          "file_path": file_path,
          "file_handle_id": file_handle_id,
          "chunk_index": chunk_index,
          "content": content,
          "metadata": metadata,  # 包含 embedding 等
          "created_at": created_at
        }

        meta_list.append(meta)
        vectors.append(vector.astype(np.float32))

    if total_rows > 0:
      logger.debug(f"从数据库加载了 {total_rows} 行数据，成功处理 {len(meta_list)} 行，跳过 {skipped_rows} 行")

    # logger.debug(f"Processed vectors count: {len(vectors)}")

    if not vectors:
      logger.warning("未加载到任何有效向量数据，将返回空的 meta_list 和空矩阵")
      return meta_list, np.zeros((0, 1), dtype=np.float32)

    # 构建归一化向量矩阵
    vectors_matrix = np.stack(vectors, axis=0)  # (N, d)
    norms = np.linalg.norm(vectors_matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1
    vectors_matrix = vectors_matrix / norms  # L2 normalize
    logger.info(f"成功加载 {len(meta_list)} 条记录用于检索，向量维度: {vectors_matrix.shape[1]}")
    return meta_list, vectors_matrix

  def delete_from_sqlite_by_filters(self, **filters) -> int:
        """
        根据传入的过滤条件删除 SQLite 中的文档。
        注意：此实现直接删除整行记录。
        
        Args:
            **filters: 动态过滤条件。例如: filename="test.pdf", file_handle_id="task_123"
                       注意：数据库字段名为 'file_path'，所以调用时应传入 file_path=xxx。
                       
        Returns:
            int: 删除的记录数量
        """
        # 1. 过滤掉空值 (None 或 空字符串)
        valid_filters = {}
        for key, value in filters.items():
            if value is not None and value != "":
                # 如果传入的是 'filename'，通常对应数据库的 'file_path'
                # 这里假设调用方传入的 key 是数据库实际的列名 (如 file_path, file_handle_id)
                valid_filters[key] = value

        if not valid_filters:
            logger.debug("[delete_from_sqlite_by_filters] 未提供有效的过滤条件，未执行删除。")
            return 0

        # 2. 构建 SQL 条件
        # 使用 'AND' 连接所有条件
        conditions = []
        params = []
        for key, value in valid_filters.items():
            conditions.append(f"{key} = ?")
            params.append(value)
        
        where_clause = " AND ".join(conditions)
        sql = f"DELETE FROM document_chunks WHERE {where_clause}"

        try:
            with _safe_write_connection(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute(sql, params)
                deleted_count = cursor.rowcount
                logger.info(f"[SQLite Delete] 成功删除 {deleted_count} 条记录。条件: {valid_filters}")
                return deleted_count

        except Exception as e:
            logger.error(f"[SQLite Delete] 删除操作发生异常: {e}")
            return 0


# ── 全局实例（延迟初始化）──
_chunk_manager: "DocumentChunkManager | None" = None


def get_chunk_manager(db_path: str | Path | None = None) -> DocumentChunkManager:
    """获取 DocumentChunkManager 单例"""
    global _chunk_manager
    if _chunk_manager is None:
        if db_path is None:
            from .config import device_doc_config
            db_path = str(device_doc_config.VECTOR_DB_DIR)
        _chunk_manager = DocumentChunkManager(str(db_path))
    return _chunk_manager
