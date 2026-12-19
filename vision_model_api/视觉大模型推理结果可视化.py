"""调用视觉大模型推理服务，对目录中的图片进行检测，并把检测框绘制到结果图片上。

用法:
    1. 按需修改下方「配置区」中的 URL、原图目录与结果目录；
    2. 运行: python 推理结果可视化.py

说明:
    - 会递归遍历原图目录，并在结果目录中保持相同的子目录结构；
    - 推理日志同时输出到终端和 infer_logs.txt。
"""

import base64
import os
import time
from pathlib import Path
from typing import Callable, Iterator, List, Tuple

import requests
import urllib3
from PIL import Image, ImageDraw, ImageFont, ImageOps

# ==================== 配置区 ====================
# 推理服务地址（按需取消注释切换）
# URL = "http://172.18.137.102:8080"  # 不经过平台 LB 负载均衡，{容器 IP}:8080
# URL = "https://172.24.107.218:30334/v1/infer/7d77b928-f6d7-45e0-805f-1fdfe2b8b625"  # 三电机微调前的 L2 推理服务
# URL = "https://172.24.107.218:30334/v1/infer/e7b99382-22f3-4c76-8d48-df970d20299a"  # masite 推理服务
# URL = "https://192.168.190.216:31004/6ad0d8a600304a5b9f17ec1e873d30e7/infer-api/proxy/service/9b2946cf-2992-46f3-91c5-879d54acd8b9/"  # 双电机微调后的 L2 推理服务
URL = "http://192.168.186.12:31004/3596ece5-1f08-4d93-b7e6-3bb6774693aa/"  # 双电机微调后的 L2 推理服务

ORIGIN_IMG_DIR = Path(r"D:\江淮汽车\数据集\1118底盘护板\源")  # 原图目录
RESULT_IMG_DIR = Path(r"D:\江淮汽车\数据集\1118底盘护板\3")  # 结果图片保存目录
LOG_FILE_PATH = Path("infer_logs.txt")  # 推理日志文件

# 请求头（如平台需要鉴权，取消注释并填入对应 token）
HEADERS = {
    "Content-Type": "application/json",
    # "X-Apig-AppCode": r"793d338d-9ae0-42b4-ab22-e6dfab1a6cc5_632F37798B67C34EE8D9512A9EAE6BD06075A837087770CB23C85B0FE0CA4252",
    # "X-Auth-Token": r"<masite 平台 token>",
}

FONT_PATH = "./STKAITI.TTF"  # 绘制标签所用字体文件
FONT_SIZE = 30  # 标签字号
BOX_WIDTH = 6  # 检测框线宽
REQUEST_TIMEOUT = 60  # 单次请求超时时间（秒）

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".bmp", ".gif")
NORMAL_COLOR = (0, 255, 0)  # 正常标签框颜色（绿）
NG_COLOR = (255, 0, 0)  # NG 标签框颜色（红）

# 推理服务为自签名 HTTPS，关闭证书校验时屏蔽告警
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


# ==================== 功能函数 ====================
def encode_image(image_path: Path) -> str:
    """将图片文件编码为 Base64 字符串。"""
    return base64.b64encode(image_path.read_bytes()).decode("utf-8")


def iter_images(source_dir: Path) -> Iterator[Tuple[Path, List[Path]]]:
    """递归遍历源目录，按子目录产出 (子目录路径, 该目录下的图片列表)。"""
    for root, _dirs, files in os.walk(source_dir):
        root_path = Path(root)
        images = sorted(
            root_path / name
            for name in files
            if Path(name).suffix.lower() in IMAGE_EXTENSIONS
        )
        if images:
            yield root_path, images


def request_infer(session: requests.Session, image_path: Path, log: Callable[[str], None]) -> list:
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

    cost = round(time.time() - start_time, 1)
    print(f">>>>>> {response.text} the cost time is: {cost} sec.")
    return result_list


def draw_detections(image_path: Path, result_list: list, save_path: Path) -> None:
    """在原图上绘制检测框与标签文字，并保存到 save_path。"""
    with Image.open(image_path) as src_image:
        image = ImageOps.exif_transpose(src_image).copy()

    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(FONT_PATH, FONT_SIZE, encoding="utf-8")

    for result in result_list:
        box = result.get("Box")
        if not box:
            continue

        x, y = box["X"], box["Y"]
        width, height = box["Width"], box["Height"]
        label = result.get("label", "")
        score = float(result.get("Score", 0.0))
        color = NG_COLOR if "NG" in label else NORMAL_COLOR

        draw.rectangle([x, y, x + width, y + height], outline=color, width=BOX_WIDTH)
        draw.text((x, y - 60), f"{label} {score:.3f}", fill=color, font=font)

    image.save(save_path)


# ==================== 主流程 ====================
def main() -> None:
    """遍历原图目录，逐张调用推理服务并保存标注结果图。"""
    RESULT_IMG_DIR.mkdir(parents=True, exist_ok=True)
    session = requests.Session()

    with LOG_FILE_PATH.open("w", encoding="utf-8") as log_file:

        def log(message: str) -> None:
            """同时打印到终端并写入日志文件。"""
            print(message, end="")
            log_file.write(message)

        for root_dir, images in iter_images(ORIGIN_IMG_DIR):
            # 在结果目录中创建与源目录对应的子目录
            rel_dir = root_dir.relative_to(ORIGIN_IMG_DIR)
            target_dir = RESULT_IMG_DIR / rel_dir
            target_dir.mkdir(parents=True, exist_ok=True)

            for image_path in images:
                result_list = request_infer(session, image_path, log)
                if result_list:
                    draw_detections(image_path, result_list, target_dir / image_path.name)
                    log(f"{image_path} 推理结果 {result_list}！\n")
                else:
                    log(f"{image_path} 未能成功进行推理！\n")


if __name__ == "__main__":
    main()
