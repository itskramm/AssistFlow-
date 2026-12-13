import sqlite3
from pathlib import Path
from types import SimpleNamespace

from app.api.routes import admin


class ProbeCollection:
    def document(self, _key): return self
    def get(self, timeout=None): return SimpleNamespace(exists=False)


class ProbeDB:
    def collection(self, _name): return ProbeCollection()
    def get_all(self, refs): return []


def test_health_reports_evidence_and_never_calls_unverified_email_operational(monkeypatch, tmp_path):
    for key in ("EMAILJS_SERVICE_ID", "EMAILJS_PUBLIC_KEY", "EMAILJS_TEMPLATE_ID"):
        monkeypatch.delenv(key, raising=False)
    chroma_path = tmp_path / "chroma"
    chroma_path.mkdir()
    (chroma_path / "active_knowledge_collection").write_text("assistflow-test", encoding="utf-8")
    sqlite_path = tmp_path / "offline.db"
    with sqlite3.connect(sqlite_path) as connection:
        connection.execute("CREATE TABLE offline_protocols (id INTEGER)")
        connection.execute("INSERT INTO offline_protocols VALUES (1)")
    monkeypatch.setattr(admin, "CHROMA_DB_PATH", str(chroma_path))
    monkeypatch.setattr(admin, "OFFLINE_DB_PATH", str(sqlite_path))

    chat_service = SimpleNamespace(_chroma=SimpleNamespace(get_collection=lambda name:
        SimpleNamespace(count=lambda: 4)))
    request = SimpleNamespace(state=SimpleNamespace(firestore=ProbeDB()),
        app=SimpleNamespace(state=SimpleNamespace(chat_service=chat_service)), headers={})
    result = admin.system_health(request, identity={"role": "superadmin"})
    assert result["services"]["firestore"]["status"] == "operational"
    assert result["services"]["firebase_auth"]["status"] == "operational"
    assert result["services"]["chromadb"]["status"] == "operational"
    assert result["services"]["sqlite"]["status"] == "operational"
    assert result["services"]["gemini"]["status"] == "unverified"
    assert result["services"]["emailjs"]["status"] == "not_configured"
    assert all(service.get("measured_at") for service in result["services"].values())
