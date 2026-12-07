from pathlib import Path

from . import tools_reference

(Path(__file__).resolve().parents[3] / "docs" / "ai-tools.md").write_text(tools_reference(), encoding="utf-8")
