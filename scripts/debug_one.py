# -*- coding: utf-8 -*-
"""调试：打印原始响应结构，定位空返回原因"""
import sys, json, base64, urllib.request
sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, r"D:/workbuddy_workplace/黑湖小工单pdf识别/scripts")
import ocr

n = int(sys.argv[1]) if len(sys.argv) > 1 else 45
png = f"{ocr.PAGES_DIR}/page_{n:03d}.png"
b64 = base64.b64encode(open(png, "rb").read()).decode()
payload = {"model": ocr.MODEL, "messages": [
    {"role": "system", "content": ocr.SYSTEM_PROMPT},
    {"role": "user", "content": [
        {"type": "text", "text": ocr.USER_PROMPT.format(page=n, total=106)},
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}", "detail": "original"}}]}],
    "temperature": 0.0, "max_tokens": 8192}
req = urllib.request.Request(ocr.BASE_URL, data=json.dumps(payload).encode(),
    headers={"Content-Type": "application/json", "Authorization": f"Bearer {ocr.API_KEY}"})
obj = json.loads(urllib.request.urlopen(req, timeout=300).read().decode())
ch = obj["choices"][0]
print("finish_reason:", ch.get("finish_reason"))
print("usage:", obj.get("usage"))
msg = ch["message"]
print("keys:", list(msg.keys()))
print("content repr:", repr(msg.get("content"))[:600])
for k in msg:
    if k != "content":
        print(f"--{k}--", repr(msg[k])[:800])
