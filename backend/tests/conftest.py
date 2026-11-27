import os
import sys
from pathlib import Path

import pytest

# 테스트 중에는 스케줄러·Redis·실제 API 키를 쓰지 않는다
os.environ["RUN_SCHEDULER"] = "0"
os.environ.pop("REDIS_URL", None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cache  # noqa: E402
from services import public_data  # noqa: E402

API_KEY = "TESTKEY123"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Every test gets an empty file cache and a fake API key."""
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(cache, "_redis", None)
    monkeypatch.setattr(cache, "_redis_init", True)
    monkeypatch.setattr(public_data, "PUBLIC_DATA_API_KEY", API_KEY)
    yield tmp_path
