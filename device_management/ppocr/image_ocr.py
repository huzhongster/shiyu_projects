#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
单张图片ocr识别
"""
import logging
import os
import time
from typing import List, Dict, Any

import cv2
import numpy as np
import onnxruntime as ort

from .ppocr_utils.text_system import TextSystem

# 导入优化配置
try:
  # 设置ONNX运行时优化选项
  ort.set_default_logger_severity_level(3)
except AttributeError:
  # 兼容不同版本的onnxruntime
  pass

# ── 模型路径（延迟加载）──
def _get_model_dir() -> str:
    """获取 PPOCR 模型目录"""
    env_path = os.getenv('PPOCR_PATH')
    if env_path:
        return env_path
    try:
        from ...config import device_doc_config
        return str(device_doc_config.PPOCR_MODEL_DIR)
    except ImportError:
        # 兼容旧路径
        return os.path.join(os.path.dirname(__file__), "..", "..", "static", "ppocr-v5")

MODEL_DIR = _get_model_dir()

# 设置日志
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# 全局单例实例
_singleton_ocr_instance = None


class Args:
  """参数类，模拟PP-OCR的参数"""

  def __init__(self, **kwargs):
    self.__dict__.update(kwargs)


class OptimizedPPOCRv5:
  """优化的PP-OCRv5 OCR识别器"""

  def __init__(self, model_dir: str = None):
    """
    初始化OCR模型

    Args:
        model_dir: 模型目录路径，如果为None则使用默认相对路径
    """
    self.model_dir = model_dir or MODEL_DIR
    # 检查模型文件
    det_model = os.path.join(self.model_dir, "ppocrv5_mobile_det_infer.onnx")
    rec_model = os.path.join(self.model_dir, "ppocrv5_mobile_rec_infer.onnx")
    cls_model = os.path.join(self.model_dir, "ch_ppocr_mobile_v2.0_cls_infer.onnx")

    for model_path in [det_model, rec_model, cls_model]:
      if not os.path.exists(model_path):
        raise FileNotFoundError(f"模型文件不存在: {model_path}")

    # 字符字典路径 - 使用动态构建
    dict_path = os.path.join(self.model_dir, "ppocrv5_dict.txt")

    # 初始化TextSystem
    self.text_system = self.init_text_system(self.model_dir, dict_path)
    logger.info("PP-OCRv5模型初始化成功")

  def init_text_system(self, model_dir: str, dict_path: str = None) -> TextSystem:
    """初始化文本识别系统"""
    # 加载模型
    det_model_path = os.path.join(model_dir, "ppocrv5_mobile_det_infer.onnx")
    rec_model_path = os.path.join(model_dir, "ppocrv5_mobile_rec_infer.onnx")
    cls_model_path = os.path.join(model_dir, "ch_ppocr_mobile_v2.0_cls_infer.onnx")

    # 加载ONNX模型
    sess_opts = ort.SessionOptions()
    sess_opts.log_severity_level = 3
    providers = ["CPUExecutionProvider"]

    det_net = ort.InferenceSession(det_model_path, providers=providers, sess_options=sess_opts)
    rec_net = ort.InferenceSession(rec_model_path, providers=providers, sess_options=sess_opts)
    cls_net = ort.InferenceSession(cls_model_path, providers=providers, sess_options=sess_opts)

    # 构建参数
    args = Args(
      # 模型对象
      det_model=det_net,
      rec_model=rec_net,
      cls_model=cls_net,

      # 算法参数
      det_algorithm="DB",
      rec_algorithm="SVTR_LCNet",
      cls_algorithm="Cls",

      # 检测参数
      det_limit_side_len=960,
      det_limit_type="max",
      det_db_thresh=0.3,
      det_db_box_thresh=0.7,
      det_db_unclip_ratio=2.0,
      det_db_score_mode="fast",
      det_box_type="quad",

      # 识别参数
      rec_image_shape="3, 48, 320",
      rec_batch_num=6,
      max_text_length=25,
      rec_char_dict_path=dict_path,
      use_space_char=True,

      # 分类参数
      cls_image_shape="3, 48, 192",
      cls_batch_num=6,
      cls_thresh=0.9,
      label_list=["0", "180"],

      # 通用参数
      use_onnx=True,
      use_gpu=False,
      use_xpu=False,
      use_npu=False,
      ir_optim=True,
      use_tensorrt=False,
      use_mlu=False,
      enable_mkldnn=True,
      cpu_threads=10,
      use_angle_cls=True,
      drop_score=0.5,
      vis_font_path=None,
      use_dilation=False
    )

    return TextSystem(args)

  def predict(self, image: np.ndarray) -> List[Dict[str, Any]]:
    """
    对图像进行OCR识别

    Args:
        image: 输入图像 (BGR格式)

    Returns:
        识别结果列表
    """
    try:
      # 调用TextSystem进行预测 (返回4个值)
      dt_boxes, rec_res, scores, sort_indices = self.text_system(image)

      results = []
      if dt_boxes is not None and rec_res is not None:
        for box, (text, confidence) in zip(dt_boxes, rec_res):
          # 转换框坐标为列表
          box_coords = []
          for point in box:
            box_coords.extend([float(point[0]), float(point[1])])

          # 安全处理置信度 - 使用更好的错误处理
          if isinstance(confidence, np.ndarray):
            if confidence.size == 1:
              conf_value = float(confidence.item())
            else:
              conf_value = float(confidence[0])
          else:
            conf_value = float(confidence)

          # 添加置信度范围检查
          conf_value = max(0.0, min(1.0, conf_value))

          results.append({
            "text": text,
            "confidence": conf_value,
            "box": box_coords,
            "box_type": "quad"  # 框类型
          })

      return results

    except Exception as e:
      logger.error(f"OCR预测失败: {str(e)}")
      return []


def perform_ocr_on_image(image_path: str, ocr_model: OptimizedPPOCRv5) -> str:
  """
  对单张图片进行OCR识别并返回文本内容

  Args:
      image_path: 图片文件路径
      ocr_model: OCR模型实例

  Returns:
      识别出的文本内容
  """
  logger.info(f"正在处理图片: {image_path}")

  # 读取图像
  image = cv2.imread(image_path)
  if image is None:
    logger.error(f"无法读取图像: {image_path}")
    return ""

  # 记录开始时间

  start = time.time()

  # 执行OCR识别
  try:
    results = ocr_model.predict(image)
    # 计算处理时间
    processing_time = time.time() - start

    # 提取文本内容
    if results:
      text_results = []
      logger.info(f"识别结果 (共 {len(results)} 个文本块, 耗时: {processing_time:.2f}s):")
      for i, result in enumerate(results):
        text = result["text"]
        confidence = result["confidence"]
        text_results.append(text)
        logger.info(f"  [{i + 1}] {text} (置信度: {confidence:.3f})")

      # 返回所有文本，用空格连接
      return " ".join(text_results)
    else:
      logger.info(f"未识别到文字 (耗时: {processing_time:.2f}s)")
      return ""

  except Exception as e:
    logger.error(f"OCR识别失败: {str(e)}")
    import traceback
    traceback.print_exc()
    return ""


def init_ocr_model(model_dir: str = None) -> OptimizedPPOCRv5:
  """
  初始化OCR模型的单例函数

  Args:
      model_dir: OCR模型目录路径，默认为None使用相对路径

  Returns:
      OCR模型实例
  """
  global _singleton_ocr_instance

  if _singleton_ocr_instance is not None:
    logger.info("返回已存在的OCR模型实例")
    return _singleton_ocr_instance

  logger.info("初始化新的OCR模型实例")
  _singleton_ocr_instance = OptimizedPPOCRv5(model_dir)
  logger.info("PP-OCRv5模型初始化成功")

  return _singleton_ocr_instance


def extract_text_from_image(image_path: str, model_dir: str = None) -> str:
  """
  从图片中提取文本内容的主函数

  Args:
      image_path: 图片文件路径
      model_dir: OCR模型目录路径，默认为None使用相对路径

  Returns:
      识别出的文本内容
  """
  try:
    # 检查图片文件是否存在
    if not os.path.exists(image_path):
      logger.error(f"图片文件不存在: {image_path}")
      return ""

    # 使用单例模式获取OCR模型
    # 如果model_dir为None，使用全局MODEL_DIR
    actual_model_dir = MODEL_DIR if model_dir is None else model_dir
    ocr_model = init_ocr_model(str(actual_model_dir))

    # 执行OCR识别
    text_content = perform_ocr_on_image(image_path, ocr_model)

    return text_content

  except Exception as e:
    logger.error(f"处理过程中发生错误: {str(e)}")
    import traceback
    traceback.print_exc()
    return ""
