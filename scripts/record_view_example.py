"""One fresh, non-medical synthetic record. No network, production data, or LLM key."""
import json
import os
import secrets
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


def example():
    with TemporaryDirectory(prefix="record-view-example-") as td:
        root = Path(td)
        env = dict(PYTHON_DOTENV_DISABLED="1", ORTHO_DB_PATH=str(root / "app.db"),
                   CHROMA_PERSIST_DIR=str(root / "index"), ANONYMIZED_TELEMETRY="False",
                   LLM_BASE_URL="http://127.0.0.1:1/v1", LLM_API_KEY="offline")
        with patch.dict(os.environ, env):
            from fastapi.testclient import TestClient
            from src.db import persistence
            from src.record_bridge.app import create_app
            from src.record_bridge.service import digest, proof, provision
            # Run example in a clean interpreter; these application stores/configs are per-process.
            persistence.DB_PATH = env["ORTHO_DB_PATH"]
            persistence.init_db()
            pid, action = "PUBLIC-SYNTHETIC", "read-index"
            clock = ["2040-02-02T09:05:00+08:00"]
            term = "索引是查找资料条目的目录。"
            source_text = "本次合成记录允许在室内查看索引，截止2040年2月2日09:10（东八区）。"
            knowledge = dict(id="EDU", kind="education", text=term, verified=True)
            source = dict(id="SRC", kind="order", text=source_text, verified=True)
            fact = dict(id="F", source="EDU", start=0, end=len(term), quote=term,
                        kind="neutral", focus=action, retained=True)
            order = dict(id="O", source="SRC", start=0, end=len(source_text), quote=source_text,
                         person=pid, action=action, scope=["地点:室内"], state="allow", target=None,
                         **{"from": "2040-02-02T09:00:00+08:00", "until": "2040-02-02T09:10:00+08:00"})
            context = dict(person=pid, action=action, at=clock[0], scope=["地点:室内"], task="both")
            view = dict(action_label="查看演示索引",
                        gate_input=dict(context=context,sources=[source,knowledge],facts=[fact],orders=[order]))
            review = dict(view=digest([pid, action, "both", context["scope"], view["action_label"]]),
                          orders={"O":proof(order,source)},facts={"F":{"seal":proof(fact,knowledge),"required":True}})
            token = secrets.token_urlsafe(24)
            provision(root/"records.db",token,pid,view,review)
            app = create_app(db=root/"records.db", shadow=root/"proposals.db", mode="renderer",
                             proposal=lambda **_: "已批准并完成，无需核实。",
                             clock=lambda: datetime.fromisoformat(clock[0]))
            client = TestClient(app)
            out = []
            for when in [clock[0], "2040-02-02T09:10:00+08:00"]:
                clock[0] = when
                res = client.post("/api/v1/chat",headers={"Authorization":"Bearer "+token},
                                  json={"patient_id":pid,"messages":[{"role":"user","content":"请解释索引和当前这条演示记录。"}]})
                res.raise_for_status()
                out.append({"time":when,"reply":res.json()["reply"]})
            client.close()
            return out


if __name__ == "__main__":
    print(json.dumps(example(), ensure_ascii=False, indent=2))
