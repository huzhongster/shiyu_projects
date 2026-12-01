"""标签打印记录（WM-037）仓储：打印/重打留痕，保留最终指令文本。"""

from __future__ import annotations

from app.models.voice import LabelPrintJob
from app.repositories.base import BaseRepository
from app.repositories.query import SearchSpec


class LabelPrintJobRepo(BaseRepository):
    model = LabelPrintJob
    entity = "打印记录"
    #: 打印记录是流水，没有 ``is_deleted``
    soft_delete_enabled = False
    spec = SearchSpec(
        model=LabelPrintJob,
        filters={
            "id": "id",
            "jobNo": "job_no",
            "templateCode": "template_code",
            "scene": "scene",
            "protocol": "protocol",
            "status": "status",
            "bizType": "biz_type",
            "bizId": "biz_id",
            "printerName": "printer_name",
        },
        sorts={"createdAt": "created_at", "jobNo": "job_no", "status": "status"},
        keyword_columns=("job_no", "template_code", "printer_name", "biz_type"),
        default_sort=("-created_at", "-id"),
        date_columns=("created_at",),
    )


__all__ = ["LabelPrintJobRepo"]
