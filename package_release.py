"""Create a clean delivery ZIP: python3 package_release.py [output.zip]."""
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parent
out = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT.parent / (ROOT.name + '_release.zip')
excluded = {'.venv', 'venv', '__pycache__', '.git', '__MACOSX', '.DS_Store', '.pytest_cache', '.mypy_cache'}
with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
    for p in sorted(ROOT.rglob('*')):
        rel = p.relative_to(ROOT)
        if any(part in excluded for part in rel.parts) or p.is_symlink():
            continue
        if not p.is_file() or p == out or p.suffix in {'.pyc', '.pyo', '.zip'}:
            continue
        if p.name.startswith('.env') and p.name != '.env.example':
            continue
        z.write(p, Path(ROOT.name) / rel)
print(out)
