# ingestion · M4 合规采集与解析入库

> 对应系统架构 M4 / PRD FR-004/005（多格式上传解析、OCR 与多模态降级、
> 质量复核、单 URL 合规导入）。

**待开工。** 契约已有骨架：`contracts/ingestion.py`（PageQualityPort / VisionPort）。

开工时在本目录内组织：五格式解析（PDF/DOCX/TXT/MD/HTML）、OCR 与降级识别、
内容质量复核、入库流水线与发布、Worker 任务（`tasks.py`，Worker 入口约定见
`src/pyknora/worker/README.md`）、URL 合规导入。
