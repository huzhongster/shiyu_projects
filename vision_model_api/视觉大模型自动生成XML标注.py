"""调用视觉大模型推理服务，为目录中的 JPG 图片自动生成 PASCAL VOC 格式的 XML 标注文件。

用法:
    1. 按需修改下方「配置区」中的 URL 与图片目录；
    2. 运行: python 自动生成XML标注.py

说明:
    - 递归处理图片目录下所有 .jpg 图片，XML 与对应图片保存在同一目录；
    - 推理日志写入图片目录下的「自动标注日志_0821_96.txt」。
"""

import base64
import os
import time
from pathlib import Path
from typing import Callable, List, Optional, Tuple
from xml.etree.ElementTree import Element, ElementTree, SubElement

import requests
import urllib3
from PIL import Image, ImageOps

# ==================== 配置区 ====================
URL = r"http://192.168.186.12:31004/9b274b76-1c46-44b5-8564-ddadf277292a/"  # 推理服务地址

# 请求头（如平台需要鉴权，取消注释并填入对应 token）
HEADERS = {
    "Content-Type": "application/json",
    # "X-Apig-AppCode": r"793d338d-9ae0-42b4-ab22-e6dfab1a6cc5_632F37798B67C34EE8D9512A9EAE6BD06075A837087770CB23C85B0FE0CA4252",
    # "X-Auth-Token": r"<masite 平台 token>",
}

ORIGIN_IMG_DIR = Path(
    r"D:\江淮汽车\数据集\20261104_场景105、106整改\测试集\106_以太网线束1（车身线束）-右MDL尾灯-车载以太连接器1&车身线束-右侧围后组合灯总成"
)  # 图片目录
LOG_FILE_NAME = "自动标注日志_0821_96.txt"  # 日志文件名（位于图片目录下）

IMAGE_EXTENSION = ".jpg"  # 需要处理的图片扩展名
REQUEST_TIMEOUT = 20  # 单次请求超时时间（秒）

# 推理服务为自签名 HTTPS，关闭证书校验时屏蔽告警
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


# ==================== 工具函数 ====================
def encode_image(image_path: Path) -> str:
    """将图片文件编码为 Base64 字符串。"""
    return base64.b64encode(image_path.read_bytes()).decode("utf-8")


def get_image_size(image_path: Path) -> Tuple[int, int]:
    """读取图片尺寸（先按 EXIF 方向信息校正，避免图片被旋转）。"""
    with Image.open(image_path) as image:
        transposed = ImageOps.exif_transpose(image)
        return transposed.size


def indent_xml(element: Element, level: int = 0) -> None:
    """递归为 XML 元素添加换行与缩进，便于人工阅读。"""
    indent = "\n" + level * "\t"
    if len(element):
        if not element.text or not element.text.strip():
            element.text = indent + "\t"
        if not element.tail or not element.tail.strip():
            element.tail = indent
        for child in element:
            indent_xml(child, level + 1)
        if not element.tail or not element.tail.strip():
            element.tail = indent
    elif level and (not element.tail or not element.tail.strip()):
        element.tail = indent


def add_text_element(parent: Element, tag: str, text: str) -> Element:
    """创建带有文本内容的子元素并挂载到 parent 下。"""
    child = SubElement(parent, tag)
    child.text = text
    return child


# ==================== XML 构造 ====================
def build_object_element(label: str, xmin: int, ymin: int, xmax: int, ymax: int) -> Element:
    """构造单个 <object> 标注元素。"""
    obj = Element("object")
    add_text_element(obj, "name", label)
    add_text_element(obj, "pose", "Unspecified")
    add_text_element(obj, "truncated", "0")
    add_text_element(obj, "difficult", "0")
    add_text_element(obj, "occluded", "0")

    bndbox = SubElement(obj, "bndbox")
    add_text_element(bndbox, "xmin", str(xmin))
    add_text_element(bndbox, "ymin", str(ymin))
    add_text_element(bndbox, "xmax", str(xmax))
    add_text_element(bndbox, "ymax", str(ymax))
    return obj


def write_xml(
    xml_path: Path,
    filename: str,
    image_size: Tuple[int, int],
    labels: List[Tuple[str, int, int, int, int]],
) -> None:
    """构造完整的 PASCAL VOC 标注 XML 并写入文件。"""
    root = Element("annotation")
    add_text_element(root, "folder", "NA")
    add_text_element(root, "filename", filename)

    source = SubElement(root, "source")
    add_text_element(source, "database", "Unknown")

    size = SubElement(root, "size")
    add_text_element(size, "width", str(image_size[0]))
    add_text_element(size, "height", str(image_size[1]))
    add_text_element(size, "depth", "3")

    add_text_element(root, "segmented", "0")

    for label, xmin, ymin, xmax, ymax in labels:
        root.append(build_object_element(label, xmin, ymin, xmax, ymax))

    indent_xml(root)
    tree = ElementTree(root)
    with xml_path.open("wb") as out:
        out.write(b'<?xml version="1.0" encoding="UTF-8" standalone="no"?>\n')
        tree.write(out, encoding="utf-8", xml_declaration=False)


# ==================== 推理调用 ====================
def request_api(session: requests.Session, image_path: Path, log: Callable[[str], None]) -> list:
    """调用推理服务，返回检测结果列表；请求失败时记录日志并返回空列表。"""
    payload = {"images": encode_image(image_path)}
    start_time = time.time()
    try:
        response = session.post(URL, headers=HEADERS, json=payload, timeout=REQUEST_TIMEOUT, verify=False)
        response.raise_for_status()
        result_list = response.json().get("result", [])
    except (requests.RequestException, ValueError) as exc:
        log(f"{image_path} 推理失败：{exc}\n")
        return []

    cost = round(time.time() - start_time, 3)
    print(f">>>>>> {response.text} the cost time is: {cost} sec.")
    log(f"{image_path} 推理结果 {result_list}！\n")
    return result_list


def parse_labels(result_list: list) -> List[Tuple[str, int, int, int, int]]:
    """将推理结果转换为 (label, xmin, ymin, xmax, ymax) 列表。"""
    labels: List[Tuple[str, int, int, int, int]] = []
    for result in result_list:
        box = result.get("Box")
        if not box:
            continue
        x = int(box["X"])
        y = int(box["Y"])
        width = int(box["Width"])
        height = int(box["Height"])
        label = str(result.get("label", ""))
        labels.append((label, x, y, x + width, y + height))
    return labels


def process_image(
    session: requests.Session,
    image_path: Path,
    log: Callable[[str], None],
) -> Optional[Path]:
    """处理单张图片：调用推理服务并生成对应 XML，返回 XML 路径（无结果时返回 None）。"""
    result_list = request_api(session, image_path, log)
    if not result_list:
        return None

    labels = parse_labels(result_list)
    xml_path = image_path.with_suffix(".xml")
    write_xml(xml_path, image_path.name, get_image_size(image_path), labels)
    log(f"{xml_path} 创建成功！\n")
    return xml_path


# ==================== 主流程 ====================
def main() -> None:
    """遍历图片目录，为每张 JPG 图片生成 XML 标注文件。"""
    ORIGIN_IMG_DIR.mkdir(parents=True, exist_ok=True)
    session = requests.Session()

    with (ORIGIN_IMG_DIR / LOG_FILE_NAME).open("w", encoding="utf-8") as log_file:

        def log(message: str) -> None:
            """同时打印到终端并写入日志文件。"""
            print(message, end="")
            log_file.write(message)

        for root, _dirs, files in os.walk(ORIGIN_IMG_DIR):
            for file_name in sorted(files):
                if Path(file_name).suffix.lower() != IMAGE_EXTENSION:
                    continue
                process_image(session, Path(root) / file_name, log)


if __name__ == "__main__":
    main()
