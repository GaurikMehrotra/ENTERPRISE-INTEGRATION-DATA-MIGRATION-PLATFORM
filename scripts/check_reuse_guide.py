"""Execute every ```python block in docs/architecture/PROJECT2_REUSE_GUIDE.md in one namespace.

Run from the repository root:  python scripts/check_reuse_guide.py
Exits non-zero if any example fails, keeping the guide in sync with the package.
"""

import pathlib
import re
import sys
import traceback

GUIDE = pathlib.Path(__file__).resolve().parents[1] / "docs/architecture/PROJECT2_REUSE_GUIDE.md"
blocks = re.findall(r"```python\n(.*?)```", GUIDE.read_text(encoding="utf-8"), flags=re.S)
ns: dict = {"__name__": "__guide__"}
failed = 0
for i, code in enumerate(blocks, 1):
    try:
        exec(compile(code, f"<guide block {i}>", "exec"), ns)
        print(f"[ok]   block {i}")
    except Exception:  # noqa: BLE001
        failed += 1
        print(f"[FAIL] block {i}")
        traceback.print_exc()
print(f"{len(blocks) - failed}/{len(blocks)} examples passed")
sys.exit(1 if failed else 0)
