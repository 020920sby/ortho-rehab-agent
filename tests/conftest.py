"""All pytest examples use temporary stores and no external provider."""
import os
from tempfile import TemporaryDirectory

import pytest

_sandbox = TemporaryDirectory(prefix="ortho-test-")
os.environ.update(
    ORTHO_DB_PATH=f"{_sandbox.name}/records.db",
    CHROMA_PERSIST_DIR=f"{_sandbox.name}/chroma",
    ANONYMIZED_TELEMETRY="False",
    PYTHON_DOTENV_DISABLED="1",
    LLM_BASE_URL="http://127.0.0.1:1/v1",
    LLM_API_KEY="offline",
    REPORT_MODE="template",
)


@pytest.fixture(autouse=True)
def no_provider(monkeypatch):
    from src.models.llm_client import LLMClient
    from src.rag.vector_store import OrthoVectorStore

    def unexpected(*args, **kwargs):
        pytest.fail("External call in offline test. Stub the model or retrieval first.")

    monkeypatch.setattr(LLMClient, "chat", unexpected)
    monkeypatch.setattr(LLMClient, "achat", unexpected)
    monkeypatch.setattr(OrthoVectorStore, "_get_embeddings", unexpected)
