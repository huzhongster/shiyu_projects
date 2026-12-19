"""
文件名：whoosh_function.py
功能：基于 Whoosh 实现全文检索管理器，封装了索引创建、文档添加、检索及数据加载功能。
参考风格：document_chunk_manager.py
"""

import os
import json
from typing import List, Dict, Tuple, Any, Optional
from datetime import datetime
import jieba
import logging

from whoosh.index import create_in, open_dir, exists_in
from whoosh.fields import Schema, TEXT, ID, DATETIME, KEYWORD, STORED
from whoosh.qparser import QueryParser
from whoosh.analysis import Tokenizer, Token
from whoosh.qparser import MultifieldParser
from whoosh.writing import BatchWriter
from whoosh import index
from whoosh.query import Or, Term
from whoosh.qparser import QueryParser
import jieba
import logging
from typing import List, Tuple, Dict, Any

logger = logging.getLogger(__name__)

# 配置日志
logger = logging.getLogger("taos_embedding")

# ===== 自定义中文分词器 =====
class ChineseTokenizer(Tokenizer):
    def __call__(self, value, **kwargs):
        words = jieba.cut_for_search(value)
        token = Token()
        for w in words:
            if w.strip():
                token.text = w
                yield token

def ChineseAnalyzer():
    return ChineseTokenizer()

# ===== Schema 定义（新增字段）=====
WHOOSH_SCHEMA = Schema(
    # 原有字段
    id=ID(stored=True, unique=True),
    file_path=TEXT(stored=True),
    file_handle_id=TEXT(stored=True),
    chunk_index=TEXT(stored=True),
    content=TEXT(analyzer=ChineseAnalyzer(), stored=True, phrase=False),
    metadata_json=TEXT(stored=True),
    created_at=DATETIME(stored=True),

    # 新增字段 (根据你的需求添加)
    element_id=ID(stored=True, unique=False),
    title=TEXT(stored=True),
    device_id=TEXT(stored=True),
    device_name=TEXT(stored=True),
    device_type=TEXT(stored=True),
    summary=TEXT(stored=True),
    summary2=TEXT(stored=True),
    page_context=TEXT(analyzer=ChineseAnalyzer(), stored=True, phrase=False),
    keywords=TEXT(stored=True),
    from_pages=TEXT(stored=True),
    chapter_index=ID(stored=True),
    text=TEXT(analyzer=ChineseAnalyzer(), stored=True, phrase=False)
)

# ===== WhooshIndexManager 类 =====
class WhooshIndexManager:
    def __init__(self, index_dir: str):
        self.index_dir = index_dir
        self.index_name = "MAIN"
        self._init_index()

    def _init_index(self):
        """初始化索引目录和索引文件"""
        if not os.path.exists(self.index_dir):
            os.makedirs(self.index_dir)
            logger.info(f"创建索引目录: {self.index_dir}")

        index_path = os.path.join(self.index_dir, self.index_name)
        if not exists_in(self.index_dir, indexname=self.index_name):
            try:
                create_in(self.index_dir, WHOOSH_SCHEMA, indexname=self.index_name)
                logger.info(f"在目录 {self.index_dir} 中创建了新索引: {self.index_name}")
            except Exception as e:
                logger.error(f"创建索引失败: {e}")
                raise
        else:
            logger.debug(f"索引已存在，将使用现有索引: {index_path}")

    def add_document(
        self,
        doc_id: str,
        file_path: str,
        file_handle_id: str,
        chunk_index: int,
        content: str,
        metadata: Dict[str, Any],
        # 以下是新增的扩展字段 (参数顺序已根据你的调用代码调整)
        element_id: str = "",
        title: str = "",
        device_id: str = "",
        device_name: str = "",
        device_type: str = "",
        keywords: str = "",
        page_context: str = "",
        from_pages: List = None,
        chapter_index: int = 0,
        text: str = "",
        summary: str = "",
        summary2: str = ""
    ) -> bool:
        """
        向索引中添加单个文档。
        参数顺序已调整以匹配调用端的传参习惯。
        """
        try:
            ix = open_dir(self.index_dir, indexname=self.index_name)
            writer = ix.writer()

            # 构建文档数据字典
            doc_data = {
                "id": str(doc_id),
                "file_path": file_path,
                "file_handle_id": file_handle_id,
                "chunk_index": str(chunk_index),
                "content": content,
                "metadata_json": json.dumps(metadata, ensure_ascii=False) if metadata else "{}",
                "created_at": datetime.now(),
                # 扩展字段
                "element_id": element_id,
                "title": title,
                "device_id": device_id,
                "device_name": device_name,
                "device_type": device_type,
                "keywords": keywords,
                "page_context": page_context,
                "from_pages": ";".join(from_pages) if from_pages else "",
                "chapter_index": str(chapter_index),
                "text": text,
                "summary": summary,
                "summary2": summary2
            }

            writer.add_document(**doc_data)
            writer.commit()
            logger.debug(f"成功添加文档: {doc_id}")
            return True
        except Exception as e:
            logger.error(str(e))
            logger.error(f"添加文档 {doc_id} 时发生错误: {e}")
            raise

    logger = logging.getLogger(__name__)

    def search_top_k(
        self,
        query_str: str,
        k: int = 10
    ) -> List[Tuple[Dict[str, Any], float]]:
        results_list = []
        try:
            # 打开索引
            ix = index.open_dir(self.index_dir, indexname=self.index_name)
            logger.debug(f"打开索引目录: {self.index_dir}")

            with ix.searcher() as searcher:
                # 1. 手动分词
                words = [word.strip() for word in jieba.cut(query_str) if len(word.strip()) > 0]
                logger.debug(f"查询 '{query_str}' 的分词结果: {words}")

                if not words:
                    logger.warning("分词结果为空，返回空列表。")
                    return results_list

                # 2. 定义要搜索的字段列表
                search_fields = ["content", "page_context", "text"]

                # 3. 为每个词和每个字段创建 Term，并收集到一个大的 Or 查询中
                # 这样做意味着：(词1在字段A或B或C或D中) 或 (词2在字段A或B或C或D中) ...
                term_queries = []
                for word in words:
                    for field in search_fields:
                        # 确保字段存在于 Schema 中
                        if field in ix.schema:
                            term_queries.append(Term(field, word))

                # 如果没有生成任何 Term（比如字段名都不存在），则回退到简单字符串匹配
                if not term_queries:
                    logger.warning("未能生成 Term 查询，尝试使用 QueryParser 回退方案。")
                    parser = QueryParser("content", schema=ix.schema)
                    try:
                        safe_query_str = query_str.replace("(", r"\(").replace(")", r"\)").replace("[", r"\[").replace("]", r"\]")
                        query = parser.parse(safe_query_str)
                    except:
                        query = parser.parse(f'"{query_str}"')
                else:
                    # 4. 使用 Or 连接所有 Term 查询
                    query = Or(term_queries)

                # 5. 执行搜索
                hits = searcher.search(query, limit=k)
                logger.info(f"查询 '{query_str}' 返回 {len(hits)} 个结果")
                for hit in hits:
                    meta = {
                        "id": hit["id"],
                        "file_path": hit.get("file_path", ""),
                        "file_handle_id": hit.get("file_handle_id", ""),
                        "chunk_index": int(hit.get("chunk_index", "0")) if hit.get("chunk_index", "").isdigit() else 0,
                        "content": hit.get("content", ""),
                        "metadata": json.loads(hit.get("metadata_json", "{}")) if hit.get("metadata_json") else {},
                        "created_at": hit.get("created_at", datetime.now().isoformat()),
                        "element_id": hit.get("element_id", ""),
                        "title": hit.get("title", ""),
                        "device_id": hit.get("device_id", ""),
                        "device_name": hit.get("device_name", ""),
                        "device_type": hit.get("device_type", ""),
                        "keywords": hit.get("keywords", ""),
                        "page_context": hit.get("page_context", ""),
                        # 修复：将 from_pages 字符串转回列表
                        "from_pages": hit.get("from_pages", "").split(",") if hit.get("from_pages") else [],
                        "chapter_index": hit.get("chapter_index", ""),
                        "text": hit.get("text", ""),
                        "summary": hit.get("summary", ""),
                        "summary2": hit.get("summary2", "")
                    }
                    results_list.append((meta, float(hit.score)))
        except Exception as e:
            logger.error(f"检索过程中发生错误: {e}")
        return results_list

    # 根据要求添加的封装方法
    def search_similar_documents_from_whoosh(
        self,
        query: str,
        k: int
    ) -> List[Tuple[Dict[str, Any], float]]:
        return self.search_top_k(query_str=query, k=k)


    def delete_by_filters(self, **filters) -> int:
        """
        根据传入的过滤条件删除 Whoosh 索引中的文档。

        Args:
            **filters: 键值对，例如 filename="test.txt", element_id="123"

        Returns:
            int: 实际删除的文档数量
        """
        deleted_count = 0

        # 1. 必须先获取符合条件的文档序号，才能删除
        # Whoosh 的删除是基于文档序号 (docnum) 的
        with self.index.searcher() as searcher:
            # 2. 构建查询列表
            # 注意：Whoosh 的查询是基于字段的，这里假设所有字段都是 KEYWORD 或 STORED 类型
            query_list = []
            for key, value in filters.items():
                if value is not None: # 只处理非空值
                    # Term 查询用于精确匹配
                    from whoosh.query import Term
                    query_list.append(Term(key, value))

            # 3. 如果有查询条件，执行搜索
            if query_list:
                # And 操作：所有条件都必须满足
                from whoosh.query import And
                q = And(query_list)

                # 4. 搜索并获取结果
                # 注意：必须获取 "docnum" 字段才能删除
                results = searcher.search(q, limit=None) # limit=None 获取所有
                docnums_to_delete = [hit.docnum for hit in results]
                deleted_count = len(docnums_to_delete)
                
                logger.info(f"[Whoosh Delete] Found {deleted_count} document IDs to delete: {docnums_to_delete}")
                
                # 5. 必须在 writer 块中执行删除
                # 注意：这里不能在 searcher 块中直接打开 writer，需要先退出 searcher
                # 所以我们先记录 docnums，然后在 with 块外删除
                pass # 退出 searcher 上下文管理器

        # 6. 在 writer 中执行删除操作
        # 这里需要再次检查，因为 searcher 已经关闭了
        if deleted_count > 0:
            with self.index.writer() as writer:
                for docnum in docnums_to_delete:
                    try:
                        # 删除指定的文档序号
                        writer.delete_document(docnum)
                    except Exception as e:
                        # 可能文档已被删除或不存在
                        logger.info(f"[Whoosh Delete] Failed to delete document ID {docnum}: {e}")
        
        return deleted_count

    def load_all_documents(self) -> Tuple[List[Dict[str, Any]], None]:
        """
        从索引中加载所有文档（用于构建向量或迁移）。
        注意：Whoosh 不适合直接存储大量向量，此方法主要用于元数据。
        """
        meta_list = []
        try:
            ix = open_dir(self.index_dir, indexname=self.index_name)
            with ix.searcher() as searcher:
                # 遍历所有文档
                for fields in searcher.all_stored_fields():
                    meta = {
                        "id": fields["id"],
                        "file_path": fields.get("file_path", ""),
                        "file_handle_id": fields.get("file_handle_id", ""),
                        "chunk_index": int(fields.get("chunk_index", "0")) if fields.get("chunk_index", "").isdigit() else 0,
                        "content": fields.get("content", ""),
                        "metadata": json.loads(fields.get("metadata_json", "{}")) if fields.get("metadata_json") else {},
                        "created_at": fields.get("created_at", datetime.now().isoformat()),
                        "element_id": fields.get("element_id", ""),
                        "title": fields.get("title", ""),
                        "device_id": fields.get("device_id", ""),
                        "device_name": fields.get("device_name", ""),
                        "device_type": fields.get("device_type", ""),
                        "keywords": fields.get("keywords", ""),
                        "page_context": fields.get("page_context", ""),
                        "from_pages": fields.get("from_pages", []),
                        "chapter_index": fields.get("chapter_index", ""),
                        "text": fields.get("text", ""),
                        "summary": fields.get("summary", ""),
                        "summary2": fields.get("summary2", "")
                    }
                    meta_list.append(meta)
            logger.info(f"从索引加载了 {len(meta_list)} 条文档元数据")
        except Exception as e:
            logger.error(f"加载索引数据时发生错误: {e}")

        return meta_list, None


# ── 全局实例（延迟初始化）──
_whoosh_manager: "WhooshIndexManager | None" = None


def get_whoosh_manager(index_dir: str | None = None) -> WhooshIndexManager:
    """获取 WhooshIndexManager 单例"""
    global _whoosh_manager
    if _whoosh_manager is None:
        if index_dir is None:
            from .config import device_doc_config
            index_dir = str(device_doc_config.WHOOSH_INDEX_DIR)
        _whoosh_manager = WhooshIndexManager(index_dir)
    return _whoosh_manager
