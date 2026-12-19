import json
import logging
import re
import time
from string import Template
from typing import List, Dict, Any, Optional
import concurrent.futures

import httpx
from openai import OpenAI, OpenAIError

logger = logging.getLogger(__name__)

# 配置最大并发线程数
MAX_CONCURRENT_WORKERS = 50
# 切片配置
CHUNK_SIZE = 3000
CHUNK_OVERLAP = 300

def split_text_by_length(text: str, chunk_size: int = CHUNK_SIZE, chunk_overlap: int = CHUNK_OVERLAP) -> List[str]:
    """
    简单的文本切片函数，模拟 LangChain 的 CharacterTextSplitter 行为。
    按字符长度切割，并保留重叠部分以保持上下文连贯。
    """
    if not text:
        return []
    
    chunks = []
    start_idx = 0
    text_len = len(text)
    
    while start_idx < text_len:
        end_idx = start_idx + chunk_size
        chunk = text[start_idx:end_idx]
        
        # 如果还没到文末，且切分点在单词/句子中间，可以尝试优化切分点（可选，这里为了简单直接按字符切）
        # 如果需要更智能的切分（如按段落或句号），可以在这里增加逻辑
        
        chunks.append(chunk)
        
        # 移动起始指针，减去重叠部分
        start_idx += (chunk_size - chunk_overlap)
        
        # 防止死循环（当 chunk_size <= chunk_overlap 时，但这里已确保大小关系）
        if start_idx >= text_len and len(chunks) > 0:
            break
            
        # 如果最后一次切片后，start_idx 超过了长度，但在上一轮已经添加了最后一块，则退出
        if start_idx >= text_len:
            break
            
    return chunks

def process_single_chunk(args_tuple):
    """
    【线程安全函数】处理单个文本切片的大模型调用。
    """
    chunk_index, chunk_text, url, api_key, model, prompt_template = args_tuple
    
    logger.info(f"[Thread-{chunk_index}] 开始处理第 {chunk_index + 1} 个文本切片 (长度：{len(chunk_text)})")
    
    try:
        # 构造针对当前切片的 Prompt
        # 注意：建议在 prompt_template 中预留 {content} 占位符
        # 如果原 prompt_template 是完整的，这里需要动态插入 content
        final_prompt = Template(prompt_template).substitute(content=chunk_text)    
        # 调用大模型 (假设 chat 函数是线程安全的同步调用)        
        client = OpenAI(
            api_key=api_key or "abc",
            base_url=url,
            http_client=httpx.Client(
                verify=False  # 禁用SSL验证
            )
        )
        logger.debug(f"创建OpenAI客户端，base_url: {url}")

        start_time = time.time()
        completion = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": "你是一个目录摘要总结高手，帮我按照要求输出json结构化格式的数据"},
                {"role": "user", "content": final_prompt}
            ],
        temperature=0.1,
        max_tokens=8192,
        response_format={'type': 'json_object'},
        stream=False
        )
        elapsed_time = time.time() - start_time
        logger.info(f"模型调用完成，耗时: {elapsed_time:.2f}秒")        
        
        result_text = completion.choices[0].message.content.strip()
        logger.debug(f"原始响应长度: {len(result_text)} 字符")
        logger.debug(f"模型响应摘要: {result_text[:200]}...")
    
        # 尝试解析 JSON
        try:
            # 处理可能的 Markdown 代码块
            if "```json" in result_text:
                start = result_text.find("```json") + 7
                end = result_text.find("```", start)
                if end != -1:
                    result_text = result_text[start:end].strip()
            elif "```" in result_text:
                start = result_text.find("```") + 3
                end = result_text.find("```", start)
                if end != -1:
                    result_text = result_text[start:end].strip()
            
            parsed_json = json.loads(result_text)
            
            # 确保返回的是字典
            if isinstance(parsed_json, list) and len(parsed_json) > 0:
                parsed_json = parsed_json[0]
            if not isinstance(parsed_json, dict):
                parsed_json = {"raw_response": result_text}
                
            logger.info(f"[Thread-{chunk_index}] ✅ 解析成功")
            return parsed_json
            
        except json.JSONDecodeError as e:
            logger.warning(f"[Thread-{chunk_index}] JSON 解析失败：{e}. 原始响应前200字：{result_text[:200]}")
            return {
                "error": f"JSON Decode Error in chunk {chunk_index}",
                "raw_response": result_text[:500],
                "summary_list": [] # 保证有列表字段以便合并
            }
            
    except Exception as e:
        logger.exception(f"[Thread-{chunk_index}] 处理过程中发生异常：{str(e)}")
        return {
            "error": str(e),
            "chunk_index": chunk_index,
            "summary_list": []
        }

def generate_structured_summary_with_qwen_openai(url: str, api_key: str, model: str, prompt_template: str, content: str):
    """
    并行处理长文档内容，生成结构化总结。
    1. 将 content 按 3000 字符切片 (overlap 500)。
    2. 并发调用大模型处理每个切片。
    3. 合并结果：保留首个元数据，合并 summary_list。
    """
    logger.info(f"[generate_structured_summary] 开始并行处理文档，总长度：{len(content)}")
    
    # 1. 文本切片
    chunks = split_text_by_length(content, CHUNK_SIZE, CHUNK_OVERLAP)
    total_chunks = len(chunks)
    
    if total_chunks == 0:
        logger.warning("内容为空，无法生成总结")
        return {
            "title": "",
            "device_type": "",
            "device_name": "",
            "device_id": "",
            "summary_list": []
        }
    
    logger.info(f"[generate_structured_summary] 文档已切分为 {total_chunks} 个片段，启动并发处理 (Max Workers: {MAX_CONCURRENT_WORKERS})")
    
    # 2. 准备并发任务参数
    # 假设 chat 函数的签名需要根据你的实际定义调整，这里假设是 (url, key, model, sys, prompt)
    # 如果 prompt_template 需要特殊处理，请在 process_single_chunk 中调整
    tasks_args = [
        (i, chunk_text, url, api_key, model, prompt_template)
        for i, chunk_text in enumerate(chunks)
    ]
    
    all_results = []
    
    # 3. 执行并发
    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_CONCURRENT_WORKERS) as executor:
        future_to_idx = {
            executor.submit(process_single_chunk, args): args[0]
            for args in tasks_args
        }
        
        for future in concurrent.futures.as_completed(future_to_idx):
            idx = future_to_idx[future]
            try:
                res = future.result()
                # 标记来源切片索引，方便调试
                res['_source_chunk'] = idx
                all_results.append((idx, res))
                logger.info(f"[generate_structured_summary] 切片 {idx} 处理完成")
            except Exception as exc:
                logger.error(f"[generate_structured_summary] 切片 {idx} 产生未捕获异常：{exc}")
                all_results.append((idx, {"_source_chunk": idx, "error": str(exc), "summary_list": []}))
    
    # 按索引排序，保证顺序一致（虽然合并列表顺序不重要，但元数据提取希望有序）
    all_results.sort(key=lambda x: x[0])
    
    # 4. 合并结果
    logger.info("[generate_structured_summary] 开始合并各切片结果...")
    
    final_title = ""
    final_device_type = ""
    final_device_name = ""
    final_device_id = ""
    final_summary_list = []
    
    # 用于提取元数据的字段列表
    meta_fields = ["title", "device_type", "device_name", "device_id"]
    
    for idx, res_dict in all_results:
        # A. 提取元数据 (优先取第一个非空的值)
        if not final_title:
            final_title = res_dict.get("title", "")
        if not final_device_type:
            final_device_type = res_dict.get("device_type", "")
        if not final_device_name:
            final_device_name = res_dict.get("device_name", "")
        if not final_device_id:
            final_device_id = res_dict.get("device_id", "")
            
        # B. 合并 summary_list
        chunk_summaries = res_dict.get("summary_list", [])
        if isinstance(chunk_summaries, list):
            for item in chunk_summaries:
                if isinstance(item, dict):
                    # 添加来源标记（可选）
                    item["source_chunk_index"] = idx
                    # 如果原数据中有 from_pages，可以追加切片信息，例如：
                    # if "from_pages" in item:
                    #     item["from_pages"].append(f"chunk_{idx}")
                    final_summary_list.append(item)
                elif isinstance(item, str):
                    # 兼容非字典项
                    final_summary_list.append({"summary": item, "source_chunk_index": idx})
    
    # 构建最终结果
    final_result = {
        "title": final_title,
        "device_type": final_device_type,
        "device_name": final_device_name,
        "device_id": final_device_id,
        "summary_list": final_summary_list,
        "meta_info": {
            "total_chunks_processed": total_chunks,
            "successful_chunks": sum(1 for _, r in all_results if "error" not in r or not r.get("error")),
            "chunk_size": CHUNK_SIZE,
            "overlap": CHUNK_OVERLAP
        }
    }
    
    logger.info(f"[generate_structured_summary] 合并完成。标题：{final_title}, 总结条目数：{len(final_summary_list)}")
    
    return final_result


# ==============================
# 新版摘要接口：接受 LLM 实例注入
# ==============================

def _unwrap_secret(value) -> str:
    """安全解包 pydantic SecretStr / 其他 secret 类型，返回纯文本。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    # pydantic v1/v2 SecretStr
    if hasattr(value, 'get_secret_value'):
        return value.get_secret_value()
    # 兜底：尝试 str()
    return str(value)


def generate_summary(
    content: str,
    llm_instance=None,
    prompt_template: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    max_workers: int = 50,
) -> dict:
    """
    对文档内容生成结构化摘要。

    支持两种模式：
    1. 注入 LLM 实例（推荐）：传入 ChatOpenAI / OpenAI 客户端实例
    2. 显式传参：传入 api_key, base_url, model

    Args:
        content: 文档全文内容
        llm_instance: LangChain ChatOpenAI 实例或 OpenAI 客户端，优先使用
        prompt_template: 摘要 prompt 模板，不传则使用默认模板
        api_key: OpenAI API Key（llm_instance 为空时使用）
        base_url: OpenAI API Base URL（llm_instance 为空时使用）
        model: 模型名（llm_instance 为空时使用）
        max_workers: 并发线程数

    Returns:
        结构化摘要 dict，包含 title, device_type, summary_list 等
    """
    if not content or not content.strip():
        logger.warning("generate_summary: 内容为空")
        return {"title": "", "device_type": "", "device_name": "", "device_id": "", "summary_list": []}

    # 获取默认 prompt 模板
    if prompt_template is None:
        from .config import device_doc_config
        prompt_template = device_doc_config.SUMMARY_PROMPT_TEMPLATE

    # 如果注入了 LLM 实例（LangChain ChatOpenAI），提取参数
    if llm_instance is not None:
        # 尝试从 LangChain ChatOpenAI 提取配置
        if hasattr(llm_instance, 'openai_api_key'):
            raw = getattr(llm_instance, 'openai_api_key', None)
            # LangChain 用 pydantic SecretStr 包装 api_key，需解包
            api_key = api_key or (_unwrap_secret(raw) if raw else None)
        if hasattr(llm_instance, 'openai_api_base'):
            base_url = base_url or getattr(llm_instance, 'openai_api_base', None)
        if hasattr(llm_instance, 'model_name'):
            model = model or getattr(llm_instance, 'model_name', None)

        # 如果 llm_instance 本身就是 OpenAI 客户端
        if hasattr(llm_instance, 'chat') and hasattr(llm_instance.chat, 'completions'):
            raw = getattr(llm_instance, 'api_key', None)
            api_key = api_key or (_unwrap_secret(raw) if raw else None)
            base_url = base_url or getattr(llm_instance, 'base_url', None)

    if not api_key:
        logger.warning("generate_summary: 未提供 api_key，摘要功能可能失败")

    # 如果仍然没有有效的 api_key/base_url，尝试从 llm_config.json 读取
    if not api_key or not base_url:
        try:
            import json
            import os as _os
            from pathlib import Path
            _config_path = Path(__file__).resolve().parent.parent / "config" / "llm_config.json"
            _llm_cfg: dict = {}
            if _config_path.exists():
                with open(_config_path, "r", encoding="utf-8") as f:
                    _llm_cfg = json.load(f)
            # 环境变量优先（Docker/云部署无需改动镜像内配置文件）
            api_key = api_key or _os.environ.get("LLM_API_KEY") or _llm_cfg.get("api_key", "")
            base_url = base_url or _os.environ.get("LLM_BASE_URL") or _llm_cfg.get("base_url", "")
            model = model or _os.environ.get("LLM_MODEL") or _llm_cfg.get("model", model)
            logger.info("generate_summary: 从 llm_config.json / 环境变量读取了 LLM 配置")
        except Exception as e:
            logger.warning("generate_summary: 无法读取 llm_config.json: %s", e)

    # 如果完全没有 api_key 和 base_url，直接返回空结果，避免无效 API 调用
    if not api_key or not base_url:
        logger.warning("generate_summary: 缺少 api_key 或 base_url，跳过摘要生成")
        return {"title": "", "device_type": "", "device_name": "", "device_id": "", "summary_list": []}

    # 确保 base_url 包含协议头
    if base_url and not base_url.startswith(("http://", "https://")):
        base_url = "https://" + base_url

    # 使用原有的 generate_structured_summary_with_qwen_openai
    return generate_structured_summary_with_qwen_openai(
        url=base_url or "",
        api_key=api_key or "",
        model=model or "gpt-3.5-turbo",
        prompt_template=prompt_template,
        content=content,
    )