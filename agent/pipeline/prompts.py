"""prompts/ klasöründeki şablonları doldurur ($değişken biçimi)."""

from __future__ import annotations

from string import Template

from agent.config import PROMPTS_DIR


def render(name: str, **values: object) -> str:
    text = (PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")
    return Template(text).substitute({k: str(v) for k, v in values.items()})


def brand_guide() -> str:
    text = (PROMPTS_DIR / "brand_guide.md").read_text(encoding="utf-8")
    lines = [ln for ln in text.splitlines() if not ln.strip().startswith("<!--")]
    return "\n".join(lines).strip()


def examples(limit: int = 3) -> str:
    files = sorted(p for p in (PROMPTS_DIR / "examples").glob("*.md") if p.name != "README.md")
    if not files:
        return "(örnek yok)"
    return "\n\n---\n\n".join(p.read_text(encoding="utf-8").strip() for p in files[:limit])
