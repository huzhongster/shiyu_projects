import base64
import logging
import os

import httpx
from openai import OpenAI, OpenAIError
from pathlib import Path

logger = logging.getLogger("taos_embedding")


def ocr_with_qwen_vl(url: str, api_key: str, model: str, prompt_file: str, image_path: str) -> str:
  """
  使用 Qwen-VL 多模态大模型对本地图片进行 OCR 识别。

  Args:
    url: 大模型地址
    api_key: 大模型密钥
    model: 大模型名称
    prompt_file (str): 提示词配置文件路径，默认为当前目录下的 'prompt.txt'
    image_path (str): 本地图片文件的绝对或相对路径（支持 .jpg/.jpeg/.png）

  Returns:
    str: 模型返回的 OCR 识别结果文本

  Raises:
    FileNotFoundError: 图片或提示词文件不存在
    ValueError: 不支持的图片格式
    OpenAIError: API 调用失败（如认证、配额、模型错误等）
  """
  # 1. 检查图片文件是否存在
  if not os.path.isfile(image_path):
    raise FileNotFoundError(f"Image file not found: {image_path}")

  # 2. 读取提示词
  prompt_path = Path(prompt_file)
  if not prompt_path.is_file():
    raise FileNotFoundError(f"Prompt file not found: {prompt_file}")

  with open(prompt_path, "r", encoding="utf-8") as f:
    prompt_text = f.read().strip()

  if not prompt_text:
    raise ValueError("Prompt file is empty")

  # 3. 自动判断图片 MIME 类型
  ext = Path(image_path).suffix.lower()
  if ext in [".jpg", ".jpeg"]:
    mime_type = "image/jpeg"
  elif ext == ".png":
    mime_type = "image/png"
  else:
    raise ValueError(f"Unsupported image format: {ext}. Only .jpg/.jpeg/.png are supported.")

  # 4. 图片转 Base64
  with open(image_path, "rb") as image_file:
    base64_image = base64.b64encode(image_file.read()).decode("utf-8")

  # 5. 初始化 OpenAI 客户端（兼容 DashScope）
  client = OpenAI(
    api_key=api_key or "abc",
    base_url=url,
    http_client=httpx.Client(
      verify=False  # 禁用SSL验证
    )
  )

  # 6. 调用模型
  try:
    completion = client.chat.completions.create(
      model=model,  # 可替换为 qwen-vl-plus / qwen-vl-max 等
      messages=[
        {
          "role": "user",
          "content": [
            {
              "type": "image_url",
              "image_url": {
                "url": f"data:{mime_type};base64,{base64_image}"
              }
            },
            {
              "type": "text",
              "text": prompt_text
            }
          ]
        }
      ],
      max_tokens=2048  # 根据文档长度适当调整
    )
    return completion.choices[0].message.content.strip()

  except OpenAIError as e:
    raise RuntimeError(f"Qwen-VL API call failed: {e}")
