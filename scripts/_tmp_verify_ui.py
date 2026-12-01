import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from airfare_management.ai_agent.ui_knowledge import build_screen_sources  # noqa: E402

root = Path(r"C:\Airfare_Allowance\atlas-next")
t0 = time.perf_counter()
d = dict(build_screen_sources(root, root / "lib" / "i18n" / "messages.ts"))
print(len(d), "screens", sum(len(v) for v in d.values()), "chars", round(time.perf_counter() - t0, 2), "s")
tt = d["system/screens/time-tracking"]
print(tt[tt.find("## Tab: Calendar"):][:3500])
print("=" * 60)
print(d["system/screens/contracts"][:1500])
