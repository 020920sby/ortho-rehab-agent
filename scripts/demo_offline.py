"""Disposable UI/API demo with synthetic responses. Run python -m scripts.demo_offline."""
import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import uvicorn
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parents[1]


def reply(self, messages, **kwargs):
    prompt = "\n".join(m["content"] for m in messages)
    if '"daily_goal"' in prompt:
        return json.dumps({
            "daily_goal": "核对演示流程",
            "exercises": [{"name": "模拟计时任务", "frequency": "1次", "duration": "2秒",
                           "instructions": "仅演示计时和记录功能。", "caution": "无需执行任何实际动作。"}],
        })
    if '"safety_level"' in prompt:
        return json.dumps({"safety_level": "normal", "reasoning": "离线固定返回",
                           "recommendation": "仅作演示，请勿据此训练。", "requires_doctor_review": False})
    if '"patient_name"' in prompt:
        return '{"error":"offline"}'
    return "当前为离线演示，未调用模型。"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=4180)
    args = parser.parse_args()
    dist = ROOT / "src/frontend/dist"
    if not (dist / "index.html").is_file():
        parser.error("请先在 src/frontend 运行 npm run build")
    with TemporaryDirectory(prefix="rehab-preview-") as temp:
        os.environ.update(ORTHO_DB_PATH=f"{temp}/demo.db", CHROMA_PERSIST_DIR=f"{temp}/chroma",
                          PYTHON_DOTENV_DISABLED="1", LLM_BASE_URL="http://127.0.0.1:1/v1",
                          LLM_API_KEY="offline", ANONYMIZED_TELEMETRY="False", REPORT_MODE="template")
        from src.api.main import app
        from src.models.llm_client import LLMClient
        from src.rag.vector_store import OrthoVectorStore

        @app.get("/api/v1/demo")
        def demo():
            return {"mode": "synthetic", "storage": "temporary"}

        @app.middleware("http")
        async def serve_demo(request, call_next):
            if request.method == "GET" and request.url.path in {"/", "/index.html"}:
                html = (dist / "index.html").read_text().replace(
                    "<head>", '<head><meta name="offline-demo" content="synthetic">'
                )
                return HTMLResponse(html)
            return await call_next(request)

        app.mount("/", StaticFiles(directory=dist, html=True), name="offline")
        with patch.object(LLMClient, "chat", reply), patch.object(OrthoVectorStore, "search", return_value=[]):
            uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
