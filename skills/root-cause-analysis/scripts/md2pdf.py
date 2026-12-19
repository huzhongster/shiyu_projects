from playwright.sync_api import sync_playwright
import markdown2
import re
import sys


def _inject_mermaid(html: str) -> str:
    """
    将 markdown2 生成的 <pre><code class="language-mermaid"> 替换为
    Mermaid.js 可识别的 <pre class="mermaid"> 容器，以便在浏览器中渲染为矢量图。
    """
    # 匹配 markdown2 生成的 mermaid 代码块
    pattern = re.compile(
        r'<pre><code class="language-mermaid">(.*?)</code></pre>',
        re.DOTALL,
    )

    def _replace(m: re.Match) -> str:
        code = m.group(1)
        # 反转义 markdown2 做的 HTML 实体编码
        code = code.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
        return f'<pre class="mermaid">{code}</pre>'

    return pattern.sub(_replace, html)


def _inject_priority_styles(html: str) -> str:
    """
    后处理 HTML，将表格中的优先级文本（如 🔴 P0、🟠 P1）替换为带 CSS class 的 span，
    并为整行 <tr> 注入对应的行高亮 class。

    处理对象：
    1. 表格单元格内的优先级文本 → <span class="badge-pX">P0 紧急</span>
    2. 包含优先级的 <tr> → <tr class="row-pX">
    """
    # ---- 1. 把 <td> 内的优先级标记替换为 badge span ----
    # 匹配: 🔴 P0 / 🟠 P1 / 🟡 P2 / 🟢 P3，后面可能带中文描述
    priority_map = [
        (re.compile(r'🔴\s*P0(?:\s*紧急[事件]?)?'), 'badge-p0', '🔴 P0 紧急'),
        (re.compile(r'🟠\s*P1(?:\s*高[优]?[事件]?)?'), 'badge-p1', '🟠 P1 高'),
        (re.compile(r'🟡\s*P2(?:\s*中[优]?[事件]?)?'), 'badge-p2', '🟡 P2 中'),
        (re.compile(r'🟢\s*P3(?:\s*低[优]?[事件]?)?'), 'badge-p3', '🟢 P3 低'),
    ]

    def replace_td_priority(m: re.Match) -> str:
        cell = m.group(0)
        for pattern, css_class, label in priority_map:
            # 先去掉 <strong> 等内联标签再匹配
            plain = re.sub(r'<[^>]+>', '', cell)
            if pattern.search(plain):
                cell = pattern.sub(
                    f'<span class="{css_class}">{label}</span>', cell
                )
                break
        return cell

    # 匹配完整的 <td>...</td>（不含嵌套 table），支持内含 <strong> 等标签
    html = re.sub(
        r'<td>(.*?)</td>',
        lambda m: replace_td_priority(m) if not re.search(r'<table', m.group(1)) else m.group(0),
        html,
        flags=re.DOTALL,
    )

    # ---- 2. 给 <tbody> 中包含 badge-pX 的 <tr> 添加行高亮 class ----
    def add_row_class_to_tbody(tbody_match: re.Match) -> str:
        """在 <tbody> 内部处理每一行"""
        tbody_inner = tbody_match.group(1)

        def tag_row(m: re.Match) -> str:
            tr_content = m.group(1)
            for p_level in ('p0', 'p1', 'p2', 'p3'):
                if f'badge-{p_level}' in tr_content:
                    if 'class="' in m.group(0):
                        return m.group(0).replace('class="', f'class="row-{p_level} ')
                    else:
                        return f'<tr class="row-{p_level}"{tr_content}'
            return m.group(0)

        return '<tbody>' + re.sub(r'<tr(.*?)</tr>', tag_row, tbody_inner, flags=re.DOTALL) + '</tbody>'

    html = re.sub(
        r'<tbody>(.*?)</tbody>',
        add_row_class_to_tbody,
        html,
        flags=re.DOTALL,
    )

    return html


def md_to_pdf(md_path, pdf_path):
    # 1. 读取 Markdown
    with open(md_path, "r", encoding="utf-8") as f:
        md = f.read()

    # 2. MD → HTML（启用完整的扩展支持）
    html = markdown2.markdown(md, extras=[
        "tables",
        "fenced-code-blocks",
        "header-ids",
        "strike",
        "code-friendly",
        "cuddled-lists",
        "footnotes",
        "target-blank-links",
    ])

    # 3. 注入 Mermaid 容器
    html = _inject_mermaid(html)

    # 4. 注入优先级样式（badge + 行高亮）
    html = _inject_priority_styles(html)

    # 5. 用 Playwright 渲染 Mermaid 图表并导出 PDF
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-setuid-sandbox"],
        )
        page = browser.new_page()

        page.set_content(
            f"""
        <!DOCTYPE html>
        <html lang="zh-CN">
        <head>
            <meta charset="UTF-8">
            <title>PLC 报警根因分析报告</title>
            <script src="https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js"></script>
            <script>
                mermaid.initialize({{
                    startOnLoad: true,
                    theme: 'base',
                    securityLevel: 'loose',
                    flowchart: {{ useMaxWidth: true, htmlLabels: true, curve: 'basis' }},
                    gantt: {{ useMaxWidth: true, barGap: 4, fontSize: 11 }},
                    pie: {{ useMaxWidth: true, textPosition: 0.75 }},
                    themeVariables: {{
                        primaryColor: '#3b82f6',
                        primaryTextColor: '#1e293b',
                        primaryBorderColor: '#2563eb',
                        lineColor: '#94a3b8',
                        secondaryColor: '#f1f5f9',
                        tertiaryColor: '#f8fafc',
                        fontSize: '13px',
                    }},
                }});
            </script>
            <style>
                /* ============================================================
                   企业级 PLC 报警根因分析报告 — PDF 渲染样式
                   ============================================================ */

                :root {{
                    --p0: #dc2626; --p0-light: #fef2f2; --p0-border: #fca5a5;
                    --p1: #ea580c; --p1-light: #fff7ed; --p1-border: #fdba74;
                    --p2: #ca8a04; --p2-light: #fefce8; --p2-border: #fde047;
                    --p3: #16a34a; --p3-light: #f0fdf4; --p3-border: #86efac;
                    --text: #1e293b;
                    --text-secondary: #64748b;
                    --border: #e2e8f0;
                    --bg: #ffffff;
                    --bg-alt: #f8fafc;
                    --accent: #3b82f6;
                    --accent-dark: #1d4ed8;
                    --heading: #0f172a;
                }}

                /* ---------- 基础重置与排版 ---------- */
                * {{ margin: 0; padding: 0; box-sizing: border-box; }}

                body {{
                    font-family: "Noto Sans CJK SC", "Noto Sans", "DejaVu Sans", "Noto Color Emoji", sans-serif;
                    line-height: 1.75;
                    color: var(--text);
                    font-size: 13.5px;
                    background: var(--bg);
                }}

                /* 封面区域 — h1 视为报告标题 */
                h1 {{
                    font-size: 26px;
                    font-weight: 700;
                    color: #ffffff;
                    background: linear-gradient(135deg, #1e293b 0%, #334155 100%);
                    padding: 28px 32px;
                    margin: 0 0 32px 0;
                    border-bottom: 4px solid var(--accent);
                    letter-spacing: 1px;
                    border-radius: 8px;
                    page-break-after: avoid;
                }}
                h1::before {{
                    content: "📋 ";
                    font-size: 24px;
                }}

                h2 {{
                    font-size: 19px;
                    font-weight: 700;
                    color: var(--heading);
                    margin: 36px 0 16px 0;
                    padding: 10px 0 10px 16px;
                    border-left: 5px solid var(--accent);
                    background: var(--bg-alt);
                    border-radius: 0 6px 6px 0;
                    page-break-after: avoid;
                }}

                h3 {{
                    font-size: 15.5px;
                    font-weight: 700;
                    color: #334155;
                    margin: 24px 0 10px 0;
                    padding-bottom: 6px;
                    border-bottom: 1px dashed var(--border);
                    page-break-after: avoid;
                }}

                h4 {{
                    font-size: 14px;
                    font-weight: 600;
                    color: #475569;
                    margin: 18px 0 8px 0;
                    page-break-after: avoid;
                }}

                p {{ margin: 0.6em 0; }}

                /* ---------- 执行摘要卡片 ---------- */
                blockquote {{
                    margin: 20px 0;
                    padding: 20px 24px;
                    background: linear-gradient(135deg, #eff6ff 0%, #f0f9ff 100%);
                    border: 1px solid #bfdbfe;
                    border-left: 5px solid var(--accent);
                    border-radius: 8px;
                    color: var(--text-secondary);
                    font-style: normal;
                }}
                blockquote strong {{ color: var(--text); }}

                /* ---------- 表格 — 专业商务风格 ---------- */
                table {{
                    border-collapse: separate;
                    border-spacing: 0;
                    width: 100%;
                    margin: 16px 0;
                    font-size: 13px;
                    border: 1px solid var(--border);
                    border-radius: 8px;
                    overflow: hidden;
                    page-break-inside: avoid;
                }}

                thead {{ display: table-header-group; }}

                th {{
                    background: #1e293b;
                    color: #ffffff;
                    padding: 11px 14px;
                    text-align: left;
                    font-weight: 600;
                    font-size: 12.5px;
                    letter-spacing: 0.3px;
                    white-space: nowrap;
                }}
                th:first-child {{ border-radius: 8px 0 0 0; }}
                th:last-child {{ border-radius: 0 8px 0 0; }}

                td {{
                    padding: 10px 14px;
                    border-bottom: 1px solid #f1f5f9;
                    vertical-align: middle;
                }}

                tr:last-child td:first-child {{ border-radius: 0 0 0 8px; }}
                tr:last-child td:last-child {{ border-radius: 0 0 8px 0; }}

                tbody tr:nth-child(even) {{ background: #f8fafc; }}
                tbody tr:nth-child(odd) {{ background: #ffffff; }}

                /* 优先级行高亮（注入 class="row-pX"） */
                tbody tr.row-p0 {{ background: var(--p0-light) !important; border-left: 4px solid var(--p0); }}
                tbody tr.row-p1 {{ background: var(--p1-light) !important; border-left: 4px solid var(--p1); }}
                tbody tr.row-p2 {{ background: var(--p2-light) !important; border-left: 4px solid var(--p2); }}
                tbody tr.row-p3 {{ background: var(--p3-light) !important; border-left: 4px solid var(--p3); }}

                /* ---------- 优先级徽章 ---------- */
                span.badge-p0, span.badge-p1, span.badge-p2, span.badge-p3 {{
                    display: inline-block;
                    padding: 3px 12px;
                    border-radius: 20px;
                    font-weight: 700;
                    font-size: 12px;
                    letter-spacing: 0.4px;
                    white-space: nowrap;
                    line-height: 1.5;
                }}
                span.badge-p0 {{
                    background: var(--p0);
                    color: #ffffff;
                    box-shadow: 0 2px 6px rgba(220,38,38,0.25);
                }}
                span.badge-p1 {{
                    background: var(--p1);
                    color: #ffffff;
                    box-shadow: 0 2px 6px rgba(234,88,12,0.25);
                }}
                span.badge-p2 {{
                    background: var(--p2);
                    color: #ffffff;
                    box-shadow: 0 2px 6px rgba(202,138,4,0.25);
                }}
                span.badge-p3 {{
                    background: var(--p3);
                    color: #ffffff;
                    box-shadow: 0 2px 6px rgba(22,163,74,0.25);
                }}

                /* ---------- Mermaid 图表容器 ---------- */
                pre.mermaid {{
                    background: #ffffff;
                    text-align: center;
                    margin: 16px 0;
                    padding: 16px 8px;
                    border: 1px solid #e2e8f0;
                    border-radius: 8px;
                    page-break-inside: avoid;
                }}

                /* ---------- 普通代码块 ---------- */
                pre:not(.mermaid) {{
                    background: #1e293b;
                    color: #e2e8f0;
                    padding: 14px 18px;
                    border-radius: 6px;
                    white-space: pre-wrap;
                    word-break: break-word;
                    font-family: "DejaVu Sans Mono", "JetBrains Mono", "Fira Code", "Cascadia Code", "Consolas", monospace;
                    font-size: 12px;
                    line-height: 1.65;
                    margin: 12px 0;
                    page-break-inside: avoid;
                }}
                code {{
                    background: #f1f5f9;
                    color: #dc2626;
                    padding: 2px 6px;
                    border-radius: 4px;
                    font-family: "DejaVu Sans Mono", "JetBrains Mono", "Fira Code", "Consolas", monospace;
                    font-size: 12px;
                }}
                pre:not(.mermaid) code {{
                    background: transparent;
                    color: #e2e8f0;
                    padding: 0;
                }}

                /* ---------- 水平线 ---------- */
                hr {{
                    border: none;
                    border-top: 1px solid var(--border);
                    margin: 28px 0;
                }}

                /* ---------- 列表 ---------- */
                ul, ol {{
                    margin: 8px 0 8px 20px;
                    padding: 0;
                }}
                li {{
                    margin: 4px 0;
                    padding: 2px 0;
                }}
                li::marker {{ color: var(--accent); }}

                /* ---------- 强调与链接 ---------- */
                strong {{ color: var(--heading); font-weight: 700; }}
                em {{ color: #475569; }}
                a {{ color: var(--accent-dark); text-decoration: none; }}

                /* ---------- 页眉页脚（PDF 打印） ---------- */
                @page {{
                    size: A4;
                    margin: 15mm 18mm 20mm 18mm;
                    @top-center {{
                        content: "PLC 报警根因分析报告";
                        font-size: 10px;
                        color: #94a3b8;
                        font-family: "Noto Sans CJK SC", "Noto Sans", sans-serif;
                    }}
                    @bottom-center {{
                        content: "第 " counter(page) " 页";
                        font-size: 10px;
                        color: #94a3b8;
                        font-family: "Noto Sans CJK SC", "Noto Sans", sans-serif;
                    }}
                }}

                @media print {{
                    body {{
                        -webkit-print-color-adjust: exact;
                        print-color-adjust: exact;
                    }}
                    h1, h2, h3, h4 {{ page-break-after: avoid; }}
                    table {{ page-break-inside: avoid; }}
                    pre {{ page-break-inside: avoid; }}
                    blockquote {{ page-break-inside: avoid; }}
                }}

                /* ---------- 热力条辅助 ---------- */
                .heat-bar {{
                    display: inline-block;
                    height: 10px;
                    border-radius: 5px;
                    vertical-align: middle;
                    margin-right: 4px;
                }}
            </style>
        </head>
        <body>
            <div class="report-container">
                {html}
            </div>
        </body>
        </html>
        """,
            wait_until="domcontentloaded",
            timeout=120000,
        )

        # 等待 Mermaid 加载并完成所有图表的渲染
        # 策略：先等 CDN 脚本加载 → 再等 auto-init 生成 SVG
        try:
            # Step 1: 等待 Mermaid CDN 脚本加载完成（最长 20s）
            page.wait_for_function(
                "() => typeof window.mermaid !== 'undefined'",
                timeout=20000,
            )
            # Step 2: Mermaid 已通过 startOnLoad:true 自动初始化，等 SVG 渲染完
            page.wait_for_function(
                """
                () => {
                    const mermaidDivs = document.querySelectorAll('pre.mermaid');
                    if (mermaidDivs.length === 0) return true;
                    return Array.from(mermaidDivs).every(
                        div => div.querySelector('svg') !== null
                    );
                }
                """,
                timeout=30000,
            )
        except Exception:
            # Mermaid CDN 不可用或没有 Mermaid 图表时继续，不阻塞 PDF 生成
            pass

        # 生成 PDF（A4，可加 landscape 横向）
        page.pdf(path=pdf_path, format="A4", print_background=True)
        browser.close()


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("用法：python md2pdf.py 输入.md 输出.pdf")
        sys.exit(1)
    md_to_pdf(sys.argv[1], sys.argv[2])