"""After building project/, update only the bundled preview assets in this source copy."""
from pathlib import Path
import re,shutil
preview=Path("preview")
index=preview/'index.html'
s=index.read_text()
built=Path('project/dist/assets')
if not built.is_dir() or not list(built.glob("index-*.js")) or not list(built.glob("index-*.css")):
    raise SystemExit("Build the Vite project first.")
for x in (preview/'assets').iterdir():
    if x.name.startswith('index-'):x.unlink()
for x in Path('project/dist/assets').iterdir():
    shutil.copy(x,preview/'assets')
    s=re.sub(r'/assets/index-[\w-]+\.'+x.suffix[1:],'/assets/'+x.name,s)
index.write_text(s)
