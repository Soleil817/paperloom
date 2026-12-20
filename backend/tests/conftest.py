"""pytest 全局配置：必须在导入 app 之前设定环境变量。"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="paperloom-test-"))
os.environ.setdefault("PDF_DIR", str(ROOT.parent / "pdf"))
os.environ.setdefault("LLM_API_KEY", "")
os.environ.setdefault("EMBEDDING_MODE", "hash")
os.environ.setdefault("EMBEDDING_BASE_URL", "")
os.environ.setdefault("EMBEDDING_API_KEY", "")
