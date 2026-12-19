-- 生成物：device_docs 域建表 DDL（与 models 源码常量逐字节等价）
-- 来源: device_management/document_parser.py, device_management/document_chunk_manager.py
-- 生成时间: 2026-09-14T15:22:26

-- ==== device_documents ====
CREATE TABLE IF NOT EXISTS device_documents (
                task_id TEXT PRIMARY KEY,
                original_filename TEXT NOT NULL,
                original_file_path TEXT NOT NULL,
                image_paths TEXT,
                parsed_text_path TEXT,
                summary_json TEXT,
                status TEXT DEFAULT 'queued',
                total_pages INTEGER DEFAULT 0,
                total_chunks INTEGER DEFAULT 0,
                error_message TEXT,
                created_at TEXT,
                updated_at TEXT
            );

-- ==== device_doc_analysis ====
CREATE TABLE IF NOT EXISTS device_doc_analysis (
                模版ID TEXT,
                模板名字 TEXT,
                指标名称 TEXT,
                单位 TEXT,
                报警内容 TEXT,
                报警具体描述 TEXT,
                触发形式 TEXT,
                一级预警阈值 TEXT,
                二级预警阈值 TEXT,
                三级预警阈值 TEXT,
                元素ID TEXT,
                文档名字 TEXT,
                created_at TEXT
            );

-- ==== device_doc_panel ====
CREATE TABLE IF NOT EXISTS device_doc_panel (
                模版ID TEXT,
                模板名字 TEXT,
                指标名称 TEXT,
                指标描述 TEXT,
                时间滑动窗口大小 TEXT,
                指标计算公式 TEXT,
                图表类型 TEXT,
                元素ID TEXT,
                文档名字 TEXT,
                created_at TEXT
            );

-- ==== document_chunks ====
CREATE TABLE IF NOT EXISTS document_chunks (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          file_path TEXT NOT NULL,
          file_handle_id TEXT NOT NULL,  -- 即 task_id
          chunk_index INTEGER NOT NULL,
          content TEXT NOT NULL,
          embedding BLOB NOT NULL,
          metadata BLOB,
          created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
