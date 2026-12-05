import pytest


@pytest.fixture(autouse=True)
def no_real_claude(monkeypatch):
    """Testler gerçek Claude Code'u çağırmaz: "claude/..." modelleri hata verir (yedeğe geçilir).
    Claude yolunu sınayan testler subprocess.run'ı kendisi taklit eder."""
    from agent.llm import client

    def fail(*a, **kw):
        raise RuntimeError("testte gerçek claude çağrılmaz")

    monkeypatch.setattr(client.subprocess, "run", fail)
    monkeypatch.setattr(client, "claude_executable", lambda command="claude": "/bin/claude")
