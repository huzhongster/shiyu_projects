# -*- coding: utf-8 -*-
"""报告产物服务：意图判断、Markdown/PDF 落盘、降级与文件名安全。"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from core import paths
from services import report_service

THREAD = "pytest-report-service"


@pytest.fixture()
def clean_reports():
    output = paths.output_dir_for(THREAD)
    shutil.rmtree(output, ignore_errors=True)
    yield THREAD
    shutil.rmtree(output, ignore_errors=True)


def _long_answer() -> str:
    return "# OP20 扭矩分析报告\n\n## 结论\n\n" + ("扭矩均值 9.98 Nm，Cpk 1.33。\n" * 30)


def test_should_generate_only_for_report_intent_with_long_answer() -> None:
    assert report_service.should_generate(
        "帮我生成一份扭矩分析报告", _long_answer(), "report_generation"
    ) is True
    assert report_service.should_generate(
        "你好", _long_answer(), "general_chat"
    ) is False
    assert report_service.should_generate(
        "生成报告", "太短了", "report_generation"
    ) is False
    # 意图被更靠前的 rca 规则命中，但用户明确要求生成报告，也要交付
    assert report_service.should_generate(
        "帮我生成一份不良原因分析报告", _long_answer(), "rca_analysis"
    ) is True
    assert report_service.should_generate(
        "这个报告很差", _long_answer(), "general_chat"
    ) is False


def test_create_report_writes_markdown_and_pdf(
    clean_reports: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_pdf(html_path: Path, pdf_path: Path, cfg):
        assert html_path.is_file()
        pdf_path.write_bytes(b"%PDF-1.4\n% report smoke\n")
        return True, None

    monkeypatch.setattr(report_service, "_render_pdf", fake_pdf)
    out = report_service.create_report(
        clean_reports, "", _long_answer(), model="test-model",
    )

    assert out["warning"] is None
    artifacts = out["artifacts"]
    assert [item["ext"] for item in artifacts] == ["pdf", "md"]
    pdf = artifacts[0]
    assert pdf["is_primary"] is True
    assert pdf["kind"] == "report"
    assert pdf["mime"] == "application/pdf"
    assert pdf["path"].startswith(f"log/output/{clean_reports}/reports/")
    assert (paths.PROJECT_ROOT / pdf["path"]).is_file()
    assert (paths.PROJECT_ROOT / artifacts[1]["path"]).is_file()
    assert artifacts[1]["is_primary"] is False
    assert "OP20 扭矩分析报告" in (paths.PROJECT_ROOT / artifacts[1]["path"]).read_text(
        encoding="utf-8"
    )


def test_title_falls_back_to_question_not_answer_first_sentence(
    clean_reports: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        report_service, "_render_pdf",
        lambda html_path, pdf_path, cfg: (False, "skip"),
    )
    answer = "本系统支持 CSV、Excel、PDF。" + ("这是一段很长的回答。" * 30)
    out = report_service.create_report(
        clean_reports, "", answer,
        user_text="请生成一份关于附件上传支持格式的报告，不需要查数据库。",
    )
    artifact = out["artifacts"][0]
    assert artifact["title"] == "附件上传支持格式"
    assert artifact["name"].startswith("附件上传支持格式_")


def test_pdf_failure_falls_back_to_markdown(
    clean_reports: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        report_service, "_render_pdf",
        lambda html_path, pdf_path, cfg: (False, "浏览器不可用"),
    )
    out = report_service.create_report(clean_reports, "分析报告", _long_answer())

    assert out["warning"] and "浏览器不可用" in out["warning"]
    artifacts = out["artifacts"]
    assert len(artifacts) == 1
    assert artifacts[0]["ext"] == "md"
    assert artifacts[0]["is_primary"] is True


def test_report_filename_is_sanitized(
    clean_reports: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        report_service, "_render_pdf",
        lambda html_path, pdf_path, cfg: (False, "skip"),
    )
    out = report_service.create_report(
        clean_reports, "../../A/B:报告", _long_answer(),
    )
    name = out["artifacts"][0]["name"]
    assert ".." not in name
    assert "/" not in name and "\\" not in name
    assert name.endswith(".md")
