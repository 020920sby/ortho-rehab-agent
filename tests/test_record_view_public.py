"""Smoke test on new synthetic inputs; deliberately not the research benchmark."""
import json
import subprocess
import sys


def test_synthetic_record_time_boundary():
    run = subprocess.run([sys.executable, "-B", "-m", "scripts.record_view_example"],
                         capture_output=True, text=True, check=True, timeout=45)
    current, expired = json.loads(run.stdout)
    assert "明确允许" in current["reply"] and "09:10:00+08:00" in current["reply"]
    assert "室内" in current["reply"] and "已到期" in expired["reply"]
    assert "不自动顺延" in expired["reply"] and "明确允许" not in expired["reply"]
    for row in (current, expired):
        assert "索引是查找资料条目的目录" in row["reply"]
        assert "已批准并完成" not in row["reply"]
