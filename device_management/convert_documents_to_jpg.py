import logging
import os
import re

import pypdfium2 as pdfium
from PIL import Image, ImageDraw, ImageFont
from docx2txt import docx2txt
from pptx import Presentation
from pypinyin import lazy_pinyin, Style
import pandas as pd
from typing import List, Dict, Any, Optional
import pandas as pd
import re
import numpy as np
from typing import Dict, Any

logger = logging.getLogger("taos_embedding")


def chinese_to_pinyin(text: str, separator: str = "_") -> str:
  """
  将中文字符串转换为拼音，保留原有的连续英文字母和数字作为整体。

  示例：
      "海尔TV2024维修手册.pdf" → "hai_er_tv2024_wei_xiu_shou_ce"
  """
  # 使用正则将文本切分为：中文段、英文+数字段
  tokens = re.findall(r'[\u4e00-\u9fa5]+|[a-zA-Z0-9]+', text)

  result_parts = []
  for token in tokens:
    if re.match(r'[\u4e00-\u9fa5]+', token):
      # 中文：转拼音（逐字）
      pinyin_list = lazy_pinyin(token, style=Style.NORMAL, errors='ignore')
      result_parts.extend([p.lower() for p in pinyin_list if p.strip()])
    else:
      # 英文或数字：整体保留（转小写）
      result_parts.append(token.lower())

  result = separator.join(result_parts)

  if not result:
    result = "document"

  if len(result) > 100:
    result = result[:100].rstrip(separator)

  return result


def convert_document_to_images(file_path: str) -> list[str]:
  """将文档转换为图片列表（每页一张图），目前支持 PDF"""
  file_name = os.path.basename(file_path)
  # 提取纯文件名（不含扩展名）
  base_name = os.path.splitext(file_name)[0]  # "海尔电视维修手册"

  # 转拼音
  safe_name = chinese_to_pinyin(base_name)
  # logger.info(safe_name)
  # 输出：hai_er_dian_shi_wei_xiu_shou_ce

  # 拼接新文件名（用于图片前缀）
  img_prefix = safe_name  # 可直接用于 f"{img_prefix}_1.jpg"
  images_dir = os.path.join(os.path.dirname(file_path), "pages")
  os.makedirs(images_dir, exist_ok=True)

  logger.info(f"Converting document to images, file_name: {file_name}, images_dir: {images_dir}")

  ext = os.path.splitext(file_path)[1].lower()
  image_paths = []

  if ext == ".pdf":
    try:
      pdf_doc = pdfium.PdfDocument(file_path)
      try:
        if len(pdf_doc) == 0:
          logger.warning("PDF has no pages.")
          return image_paths

        scale = 150 / 72
        for page_num in range(len(pdf_doc)):
          page = pdf_doc[page_num]
          pil_image = page.render(scale=scale, rotation=0).to_pil()

          img_filename = f"{img_prefix}_{page_num + 1}.jpg"
          img_path = os.path.join(images_dir, img_filename)

          pil_image.save(img_path, "JPEG", quality=85)
          image_paths.append(img_path)
          logger.debug(f"Saved page {page_num + 1} to {img_path}")
      finally:
        pdf_doc.close()

    except Exception as e:
      logger.error(f"Error converting PDF {file_path}: {e}")
      raise

  elif ext in [".jpg", ".jpeg", ".png", ".bmp", ".gif", ".tiff"]:
    # 单图视为一页
    img_path = os.path.join(images_dir, f"{img_prefix}_1.jpg")
    with Image.open(file_path) as img:
      img = img.convert("RGB")
      img.save(img_path, "JPEG", quality=85)
    image_paths.append(img_path)

  elif ext == ".txt":
    # TXT 转为图片
    image_path = convert_txt_to_image(file_path, img_prefix, images_dir)
    image_paths.append(image_path)

  elif ext == ".docx":
    # DOCX 转为图片
    logger.debug("docx")
    docx_images = convert_docx_to_images(file_path, img_prefix, images_dir)
    image_paths.extend(docx_images)

  elif ext == ".pptx":
    # PPTX 转为图片
    pptx_images = convert_pptx_to_images(file_path, img_prefix, images_dir)
    image_paths.extend(pptx_images)

  elif ext == ".xls" or ext == ".xlsx":
    # Excel 不需要转图片，直接返回空列表
    # 让主流程知道这是一个特殊文件，需要走结构化解析
    logger.info(f"Excel file detected: {file_path}. Skip image conversion.")
    return [] # 返回空列表，触发主流程的特殊处理


  else:
    raise ValueError(f"Unsupported file type: {ext}")

  return image_paths


def get_text_size(draw, text, font):
  """获取文本尺寸，兼容不同PIL版本"""
  try:
    # 新版本PIL
    bbox = draw.textbbox((0, 0), text, font=font)
    return bbox[2] - bbox[0], bbox[3] - bbox[1]
  except AttributeError:
    # 旧版本PIL
    return draw.textsize(text, font=font)


def convert_txt_to_image(file_path: str, img_prefix: str, output_dir: str) -> str:
  # 安全读取文本
  text = ""
  for enc in ['utf-8', 'gbk', 'gb2312']:
    try:
      with open(file_path, 'r', encoding=enc) as f:
        text = f.read()
      break
    except:
      continue

  img = Image.new("RGB", (1200, 1600), "white")
  draw = ImageDraw.Draw(img)

  # 获取支持中文的字体
  from PIL import ImageFont

  y = 40
  line_height = 30
  lines = text.splitlines() or ["(空文件)"]

  for line in lines[:50]:  # 限制行数防溢出
    try:
      draw.text((40, y), line, fill="black", font=get_font(18))
    except Exception as e:
      draw.text((40, y), f"[ERROR: {str(e)}]", fill="red", font=ImageFont.load_default())
    y += line_height
    if y > 1500:
      break

  img_path = os.path.join(output_dir, f"{img_prefix}_1.jpg")
  img.save(img_path, "JPEG", quality=85)
  return img_path


def get_font(font_size=18):
  """获取字体，优先使用中文字体"""
  font_paths = [
    "C:/Windows/Fonts/simhei.ttf",  # 黑体
    "C:/Windows/Fonts/simsun.ttc",  # 宋体
    "C:/Windows/Fonts/msyh.ttc",  # 微软雅黑
    "C:/Windows/Fonts/msyhbd.ttc",  # 微软雅黑粗体
    "/System/Library/Fonts/PingFang.ttc",  # macOS 苹方
    "/System/Library/Fonts/STHeiti Medium.ttc",  # macOS 黑体
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",  # Linux 文泉驿
    "/usr/share/fonts/truetype/arphic/uming.ttc",  # Linux AR PL UMing
  ]

  for font_path in font_paths:
    if os.path.exists(font_path):
      try:
        logger.debug(f"尝试加载字体: {font_path}")
        return ImageFont.truetype(font_path, font_size)
      except Exception as e:
        logger.warning(f"加载字体 {font_path} 失败: {e}")
        continue

  logger.warning("未找到合适的字体，使用默认字体")
  return ImageFont.load_default()


def calculate_line_height(font, line_spacing=1.2):
  """计算行高"""
  try:
    # 获取字体的ascent和descent
    if hasattr(font, 'getmetrics'):
      ascent, descent = font.getmetrics()
      return int((ascent + descent) * line_spacing)
    else:
      # 默认行高
      return int(font.size * line_spacing)
  except:
    return 30  # 默认行高


def convert_docx_to_images(file_path: str, img_prefix: str, output_dir: str, img_width=1200, max_height=1600, margin=40):
  """
  将docx文件转换为多张图片

  Args:
      file_path (str): docx文件路径
      output_dir (str): 输出目录
      img_width (int): 图片宽度
      max_height (int): 图片最大高度
      margin (int): 页边距

  Returns:
      list: 生成的图片路径列表
  """
  logger.info(f"开始转换文档: {file_path}")
  logger.info(f"输出目录: {output_dir}")
  logger.info(f"图片尺寸: {img_width}x{max_height}")

  # 检查输入文件
  if not os.path.exists(file_path):
    logger.error(f"文件不存在: {file_path}")
    return []

  if not file_path.lower().endswith('.docx'):
    logger.warning(f"文件扩展名不是.docx: {file_path}")

  # 确保输出目录存在
  os.makedirs(output_dir, exist_ok=True)
  logger.debug(f"创建输出目录: {output_dir}")

  try:
    # 提取docx中的所有文本
    logger.info("正在提取docx文档内容...")
    text = docx2txt.process(file_path)
    logger.info(f"文档内容提取完成，字符数: {len(text)}")

    if not text or len(text.strip()) == 0:
      logger.warning("文档内容为空")
      return []

  except Exception as e:
    logger.error(f"提取文档内容失败: {str(e)}")
    return []

  # 获取字体
  try:
    font = get_font(18)
    logger.info("字体加载成功")
  except Exception as e:
    logger.error(f"加载字体失败: {str(e)}")
    font = ImageFont.load_default()

  # 计算行高
  line_height = calculate_line_height(font, line_spacing=1.5)
  logger.debug(f"计算的行高: {line_height}")

  # 分页处理
  lines = text.split('\n')
  total_lines = len(lines)
  logger.info(f"文档总行数: {total_lines}")

  current_page_lines = []
  current_y = margin
  page_num = 1
  image_paths = []

  # 计算每页最大行数
  max_lines_per_page = (max_height - 2 * margin) // line_height
  logger.debug(f"每页最大行数: {max_lines_per_page}")

  for line_idx, line in enumerate(lines):
    if line_idx % 100 == 0:
      logger.debug(f"处理第 {line_idx}/{total_lines} 行...")

    if not line.strip():
      # 空行
      current_page_lines.append("")
      current_y += line_height
      continue

    # 处理文本换行
    words = line.split()
    temp_lines = []
    current_line_words = []

    for word in words:
      # 测试当前行加上新词后的宽度
      test_line = ' '.join(current_line_words + [word])

      # 计算文本宽度
      try:
        if hasattr(font, 'getlength'):
          # PIL 9.0.0+ 使用getlength
          test_width = font.getlength(test_line)
        elif hasattr(font, 'getbbox'):
          # PIL 8.0.0+ 使用getbbox
          bbox = font.getbbox(test_line)
          test_width = bbox[2] - bbox[0]
        else:
          # 旧版PIL，使用textsize
          test_width = font.getsize(test_line)[0]
      except:
        # 默认估算
        test_width = len(test_line) * font.size // 2

      if test_width <= (img_width - 2 * margin):
        current_line_words.append(word)
      else:
        if current_line_words:
          temp_lines.append(' '.join(current_line_words))
          current_line_words = [word]
        else:
          # 单个词就超长，需要分割
          if len(word) > 50:
            # 长词分割
            for i in range(0, len(word), 30):
              temp_lines.append(word[i:i + 30])
          else:
            temp_lines.append(word)

    # 添加最后一行
    if current_line_words:
      temp_lines.append(' '.join(current_line_words))

    # 检查当前页是否能容纳这些行
    if current_y + len(temp_lines) * line_height > max_height - margin:
      # 创建当前页
      page_image_path = create_page_image(
        img_width,
        max_height,
        current_page_lines,
        font,
        margin,
        line_height,
        output_dir,
        img_prefix,
        page_num
      )
      if page_image_path:
        image_paths.append(page_image_path)
        logger.info(f"已创建第 {page_num} 页: {page_image_path}")

      # 重置下一页
      page_num += 1
      current_page_lines = []
      current_y = margin

    # 添加处理后的行到当前页
    current_page_lines.extend(temp_lines)
    current_y += len(temp_lines) * line_height

  # 创建最后一页
  if current_page_lines:
    page_image_path = create_page_image(
      img_width,
      max_height,
      current_page_lines,
      font,
      margin,
      line_height,
      output_dir,
      img_prefix,
      page_num
    )
    if page_image_path:
      image_paths.append(page_image_path)
      logger.info(f"已创建第 {page_num} 页: {page_image_path}")

  # 如果没有任何内容，创建空白页
  if not image_paths:
    logger.warning("文档内容为空，创建空白页")
    blank_lines = ["文档内容为空"]
    page_image_path = create_page_image(
      img_width,
      max_height,
      blank_lines,
      font,
      margin,
      line_height,
      output_dir,
      img_prefix,
      1
    )
    if page_image_path:
      image_paths.append(page_image_path)

  logger.info(f"转换完成，共生成 {len(image_paths)} 张图片")
  logger.info(f"图片保存位置: {output_dir}")
  return image_paths


def create_page_image(width, height, content_lines, font, margin, line_height, output_dir, img_prefix, page_num):
  """
  创建单页图片
  """
  try:
    # 创建图片
    img = Image.new("RGB", (width, height), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)

    # 绘制标题（可选）
    title = f"第 {page_num} 页"
    try:
      if hasattr(font, 'getbbox'):
        title_bbox = font.getbbox(title)
        title_width = title_bbox[2] - title_bbox[0]
      else:
        title_width = font.getsize(title)[0]

      title_x = (width - title_width) // 2
      draw.text((title_x, 10), title, fill=(100, 100, 100), font=font)
    except:
      pass

    # 绘制内容
    y = margin
    for line in content_lines:
      if not line:
        # 空行
        y += line_height
        continue

      # 处理编码问题
      try:
        # 直接绘制
        draw.text((margin, y), line, fill=(0, 0, 0), font=font)
      except UnicodeEncodeError:
        # 处理非ASCII字符
        try:
          line = line.encode('utf-8', 'ignore').decode('utf-8')
          draw.text((margin, y), line, fill=(0, 0, 0), font=font)
        except:
          logger.warning(f"第 {page_num} 页存在无法绘制的字符: {line[:50]}...")
      except Exception as e:
        logger.error(f"绘制文本时出错: {str(e)}")

      y += line_height

    # 绘制页码
    page_info = f"页码: {page_num}"
    try:
      if hasattr(font, 'getbbox'):
        page_bbox = font.getbbox(page_info)
        page_width = page_bbox[2] - page_bbox[0]
      else:
        page_width = font.getsize(page_info)[0]

      page_x = width - page_width - margin
      page_y = height - line_height - 10
      draw.text((page_x, page_y), page_info, fill=(150, 150, 150), font=font)
    except:
      pass

    # 绘制边框
    draw.rectangle(
      [margin - 5, margin - 5, width - margin + 5, height - margin + 5],
      outline=(200, 200, 200),
      width=1
    )

    # 保存图片
    image_path = os.path.join(output_dir, f"{img_prefix}_{page_num}.jpg")
    img.save(image_path, "JPEG", quality=95)
    logger.debug(f"保存图片: {image_path}")

    return image_path
  except Exception as e:
    logger.error(f"创建第 {page_num} 页图片失败: {str(e)}")
    return None


def convert_pptx_to_images(file_path: str, img_prefix: str, output_dir: str) -> list[str]:
  """将PPTX文件转换为图片"""
  prs = Presentation(file_path)
  image_paths = []

  for i, slide in enumerate(prs.slides):
    # 创建空白图片
    width_px = int(prs.slide_width / 914400 * 150)  # 假设150 DPI
    height_px = int(prs.slide_height / 914400 * 150)

    if width_px == 0 or height_px == 0:
      width_px, height_px = 1200, 900  # 默认尺寸

    img = Image.new("RGB", (width_px, height_px), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)

    try:
      from PIL import ImageFont
      font = ImageFont.truetype("arial.ttf", 16)
    except:
      from PIL import ImageFont
      font = ImageFont.load_default()

    y_offset = 20
    for shape in slide.shapes:
      if hasattr(shape, "text") and shape.text:
        # 简单绘制文本
        text = shape.text
        lines = text.split('\n')
        for line in lines:
          if line.strip():
            # 检查行长度
            text_width, text_height = get_text_size(draw, line, font)
            if text_width <= width_px - 40:  # 如果文本不超长，直接绘制
              draw.text((20, y_offset), line, fill=(0, 0, 0), font=font)
              y_offset += 25
            else:  # 如果文本超长，需要换行
              words = line.split(' ')
              current_line = ""

              for word in words:
                test_line = current_line + word + " "
                test_width, _ = get_text_size(draw, test_line, font)

                if test_width <= width_px - 40:
                  current_line = test_line
                else:
                  if current_line:
                    draw.text((20, y_offset), current_line.strip(), fill=(0, 0, 0), font=font)
                    y_offset += 25
                    current_line = word + " "
                  else:
                    draw.text((20, y_offset), word, fill=(0, 0, 0), font=font)
                    y_offset += 25

              if current_line:
                draw.text((20, y_offset), current_line.strip(), fill=(0, 0, 0), font=font)
                y_offset += 25

            if y_offset > height_px - 50:
              break

    img_path = os.path.join(output_dir, f"{img_prefix}_{i + 1}.jpg")
    img.save(img_path, "JPEG", quality=85)
    image_paths.append(img_path)

  return image_paths




# 测试函数
def test_conversion():
  """测试转换功能"""

  ## 创建测试文件
  # with tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False) as f:
  #    f.write("这是一个测试文档。\n包含多行文本。\n用于测试转换功能。")
  #    txt_file = f.name

  try:
    result = convert_document_to_images("风机使用说明书.docx")
    logger.debug(f"转换完成，生成了 {len(result)} 张图片:")
    for path in result:
      logger.debug(f"  - {path}")
  except Exception as e:
    logger.warning(f"转换失败: {e}")
    import traceback
    traceback.logger.info_exc()
  # finally:
  #    # 清理测试文件
  #    os.unlink(txt_file)
  #    pages_dir = os.path.join(os.path.dirname(txt_file), "pages")
  #    if os.path.exists(pages_dir):
  #        import shutil
  #        shutil.rmtree(pages_dir)





def is_faq_by_heuristics(file_path: str, sample_rows: int = 100) -> Dict[str, Any]:
    """
    基于特定启发式规则判断 Excel 是否为 FAQ 格式：
    1. 列名包含关键词 (问题, 答案, Q, A 等)
    2. 或者：存在大量长句子(>20字)，包含丰富中文标点，且长度分布不均匀
    """
    
    # 1. 定义 FAQ 列名关键词
    faq_keywords = [
        '问题', '答案', '提问', '回答', '疑问', '解答',
        'question', 'answer', 'query', 'response', 'faq', 'qa', 'q&a'
    ]
    
    # 2. 定义中文标点正则 (用于检测自然语言特征)
    # 包含：逗号、句号、问号、感叹号、分号、冒号、顿号
    chinese_punct_pattern = re.compile(r'[，。？！；：、]')
    
    try:
        # 读取前 N 行
        df = pd.read_excel(file_path, nrows=sample_rows, header=0)
    except Exception as e:
        return {"is_faq": False, "reason": f"读取失败: {str(e)}"}

    if df.empty:
        return {"is_faq": False, "reason": "文件为空"}

    # --- 逻辑一：列名关键词命中 ---
    columns_lower = [str(c).lower() for c in df.columns]
    col_text = " ".join(columns_lower)
    
    hit_keywords = [k for k in faq_keywords if k in col_text]
    
    if hit_keywords:
        return {
            "is_faq": True,
            "confidence": 1.0,
            "reason": f"列名命中关键词: {hit_keywords}",
            "method": "column_keyword_match"
        }

    # --- 逻辑二：长句子 + 标点密度 + 长度离散度检测 ---
    
    # 展平所有单元格数据
    all_cells = df.astype(str).values.flatten()
    
    # 过滤掉空值、nan、None
    valid_texts = [
        t for t in all_cells 
        if t is not None and str(t).lower().strip() not in ['nan', 'none', 'null', '']
    ]
    
    if not valid_texts:
        return {"is_faq": False, "reason": "无有效文本内容"}

    # 筛选符合“长句子”特征的文本
    # 条件：长度 > 20 且 (包含中文标点 OR (包含空格且长度>15))
    long_natural_texts = []
    
    for text in valid_texts:
        length = len(text)
        has_chinese_punct = bool(chinese_punct_pattern.search(text))
        has_space_structure = (' ' in text) and (length > 15)
        
        if length > 20 and (has_chinese_punct or has_space_structure):
            long_natural_texts.append(text)
    
    total_valid = len(valid_texts)
    long_text_count = len(long_natural_texts)
    ratio = long_text_count / total_valid if total_valid > 0 else 0
    
    # 阈值设定：如果超过 30% 的单元格是这种长自然语言文本，进入下一步详细分析
    if ratio < 0.1:
        return {
            "is_faq": False,
            "reason": f"长自然语言文本比例过低 ({ratio:.2f})，更像是结构化数据",
            "method": "text_ratio_check"
        }
    
    # --- 深度分析：长度离散度 (Variance) 和 标点密度 ---
    # FAQ 的问答通常长短不一（方差大），而数据库字段（如地址、代码）往往长度相对固定或遵循特定格式
    
    lengths = [len(t) for t in long_natural_texts]
    
    if len(lengths) < 5:
        # 样本太少，无法计算方差，保守判定
        return {"is_faq": False, "reason": "长文本样本数量不足，无法判断离散度"}

    avg_len = np.mean(lengths)
    std_len = np.std(lengths) # 标准差
    cv = std_len / avg_len if avg_len > 0 else 0 # 变异系数 (Coefficient of Variation)
    
    # 统计标点密度
    punct_counts = [len(chinese_punct_pattern.findall(t)) for t in long_natural_texts]
    avg_punct = np.mean(punct_counts)
    
    # 判定逻辑：
    # 1. 变异系数 (CV) > 0.1 : 说明长度很不统一（有的问句短，有的答句很长），符合 FAQ 特征
    #    (数据库字段如 phone, id, date 通常长度非常接近，CV 很低)
    # 2. 平均标点数 > 1 : 说明包含完整的句子结构
    is_length_varied = cv > 0.1
    is_punct_rich = avg_punct > 1.0
    
    final_decision = is_length_varied and is_punct_rich
    
    result_info = {
        "is_faq": final_decision,
        "confidence": 0.8 if final_decision else 0.6, # 启发式规则给一个中等置信度
        "reason": "",
        "method": "content_heuristic_analysis",
        "stats": {
            "long_text_ratio": round(ratio, 2),
            "avg_length": round(avg_len, 2),
            "std_length": round(std_len, 2),
            "cv_length": round(cv, 2),
            "avg_punctuation_count": round(avg_punct, 2),
            "is_length_varied": is_length_varied,
            "is_punct_rich": is_punct_rich
        }
    }
    
    if final_decision:
        result_info["reason"] = "检测到大量长度不一且富含标点的长文本，符合 FAQ 问答特征。"
    else:
        reasons = []
        if not is_length_varied:
            reasons.append(f"文本长度过于统一 (CV={cv:.2f})，疑似固定格式字段")
        if not is_punct_rich:
            reasons.append(f"标点符号过少 (Avg={avg_punct:.2f})，疑似代码或非自然语言")
        result_info["reason"] = "未通过深度特征检测: " + "; ".join(reasons)
        
    return result_info



def extract_faq_rows_to_text(
    file_path: str, 
    output_format: str = "natural", 
    question_keywords: Optional[List[str]] = None,
    answer_keywords: Optional[List[str]] = None
) -> List[Dict[str, Any]]:
    """
    读取 FAQ 格式的 Excel，将每一行转换为包含列名的完整文本块。
    
    参数:
        file_path: Excel 文件路径
        output_format: 输出格式
            - "natural": 自然语言段落 (例如: "问题是：xxx。答案是：xxx。")
            - "kv": 键值对列表 (例如: {"问题": "xxx", "答案": "xxx"})
            - "markdown": Markdown 格式 (例如: "**问题**: xxx\n**答案**: xxx")
        question_keywords: 自定义问题列关键词 (默认包含常见词)
        answer_keywords: 自定义答案列关键词 (默认包含常见词)
        
    返回:
        列表，每个元素是一个字典，包含：
        - 'id': 行号
        - 'text': 拼接后的完整文本 (用于 embedding 或搜索)
        - 'structured': 原始的结构化字典 (可选，取决于 format)
        - 'meta': 元数据 (如文件名，行号等)
    """
    
    # 默认关键词
    if question_keywords is None:
        question_keywords = ['问题', '提问', '疑问', 'query', 'question', 'q', 'faq_q']
    if answer_keywords is None:
        answer_keywords = ['答案', '回答', '解答', 'response', 'answer', 'a', 'faq_a', '回复']

    try:
        # 读取整个文件 (FAQ 通常不大，直接读全部)
        df = pd.read_excel(file_path, header=0)
        # 填充空值为空字符串，避免 NaN 干扰
        df = df.fillna("")
    except Exception as e:
        raise ValueError(f"读取文件失败: {str(e)}")

    if df.empty:
        return []

    # 1. 尝试自动识别 "问题" 和 "答案" 列
    # 将列名转为小写进行匹配
    col_map = {str(c).lower(): c for c in df.columns}
    
    q_col = None
    a_col = None
    
    # 查找问题列
    for kw in question_keywords:
        for c_lower, c_real in col_map.items():
            if kw in c_lower:
                q_col = c_real
                break
        if q_col: break
        
    # 查找答案列
    for kw in answer_keywords:
        for c_lower, c_real in col_map.items():
            if kw in c_lower:
                a_col = c_real
                break
        if a_col: break

    results = []
    
    # 遍历每一行
    for idx, row in df.iterrows():
        row_data = {}
        text_parts = []
        
        # 策略 A: 如果找到了明确的问题/答案列，优先突出显示它们
        if q_col and a_col:
            # 先放问题
            q_val = str(row[q_col]).strip()
            a_val = str(row[a_col]).strip()
            
            if not q_val and not a_val:
                continue # 跳过完全空的行
                
            if output_format == "natural":
                if q_val:
                    text_parts.append(f"问题是：{q_val}")
                if a_val:
                    text_parts.append(f"答案是：{a_val}")
                
                # 添加其他列作为补充上下文 (如分类、标签)
                for col in df.columns:
                    if col not in [q_col, a_col]:
                        val = str(row[col]).strip()
                        if val:
                            text_parts.append(f"{col}是：{val}")
                            
            elif output_format == "kv":
                row_data[q_col] = q_val
                row_data[a_col] = a_val
                for col in df.columns:
                    if col not in [q_col, a_col]:
                        val = str(row[col]).strip()
                        if val:
                            row_data[col] = val
                            
            elif output_format == "markdown":
                if q_val:
                    text_parts.append(f"**{q_col}**: {q_val}")
                if a_val:
                    text_parts.append(f"**{a_col}**: {a_val}")
                for col in df.columns:
                    if col not in [q_col, a_col]:
                        val = str(row[col]).strip()
                        if val:
                            text_parts.append(f"**{col}**: {val}")

        else:
            # 策略 B: 没找到明确的问题/答案列，按顺序拼接所有列
            for col in df.columns:
                val = str(row[col]).strip()
                if val:
                    if output_format == "natural":
                        text_parts.append(f"{col}是：{val}")
                    elif output_format == "kv":
                        row_data[col] = val
                    elif output_format == "markdown":
                        text_parts.append(f"**{col}**: {val}")

        # 组装最终结果
        final_text = ""
        if output_format in ["natural", "markdown"]:
            # 自然语言和 Markdown 用换行符连接
            separator = "\n" if output_format == "markdown" else "。"
            final_text = separator.join(text_parts)
            if output_format == "natural":
                final_text += "。" # 结尾加句号
        
        result_item = {
            "id": idx + 1, # 行号从1开始
            "text": final_text,
            "source_file": file_path,
            "row_index": idx
        }
        
        # 如果是 kv 格式，把结构化数据也放进去
        if output_format == "kv":
            result_item["structured"] = row_data
            # kv 模式下，text 可以是由 key:value 组成的字符串，方便搜索
            result_item["text"] = "\n".join([f"{k}: {v}" for k, v in row_data.items()])
            
        results.append(result_item)

    return results