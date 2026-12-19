"""Bundle a built Embodied Judgment site for local review with no HTTP server or CDN."""

import base64
import gzip
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent / "dist"


def encoded(content):
    return base64.b64encode(content).decode("ascii")


def build(target):
    page = (ROOT / "index.html").read_text()
    style = (ROOT / "styles.css").read_text()
    for font in ["epilogue", "jetbrainsmono"]:
        path = f"assets/fonts/{font}.woff2"
        style = style.replace("./" + path, "data:font/woff2;base64," + encoded((ROOT / path).read_bytes()))
        style += "\n/* " + (ROOT / f"assets/fonts/{font}-LICENSE.txt").read_text() + " */\n"
    page = "\n".join(line for line in page.splitlines() if 'rel="preload"' not in line and
                     'type="module" src=' not in line)
    page = page.replace('<link rel="stylesheet" href="./styles.css">', "<style>" + style + "</style>")
    motion = (ROOT / "assets/motion/motion.css").read_text()
    page = page.replace('<link rel="stylesheet" href="./assets/motion/motion.css">', "<style>" + motion + "</style>")
    for path, mime in [("icon.svg", "image/svg+xml"), ("handoff.webp", "image/webp"), ("assets/github.svg", "image/svg+xml")]:
        page = page.replace("./" + path, f"data:{mime};base64," + encoded((ROOT / path).read_bytes()))

    def module(path):
        return "data:text/javascript;base64," + encoded((ROOT / path).read_bytes())

    app = (ROOT / "app.js").read_text()
    for name in ["tasks.js", "labs.js", "speed.js"]:
        app = app.replace("./" + name, module(name))
    files = {}
    for name in ["cases", "data", "timing", "matched-v03", "stateful-v2", "stateful-v2-public-traces",
                 "stateful-v2-handoffs", "task-lab-v1", "speed-v1"]:
        files[name + ".json"] = encoded(gzip.compress((ROOT / (name + ".json")).read_bytes(), mtime=0))
    for family, meta in json.loads((ROOT / "data.json").read_text())["workflows"].items():
        for variant in meta["variants"]:
            name = f"workflows/{family}/{variant}.json.gz"
            files[name] = encoded((ROOT / name).read_bytes())
    scripts = f'<script type="application/json" id="offline-data">{json.dumps(files)}</script>'
    scripts += f'<script type="module">import "{module("assets/motion/motion.js")}";\n{app}</script>'
    page = "\n".join(line.rstrip() for line in page.split("\n"))
    target.write_text(page.replace("</body>", scripts + "\n</body>"), encoding="utf-8")
    print(f"{target} · {target.stat().st_size:,} bytes")


if __name__ == "__main__":
    build(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT.parent / "embodied-judgment.html")
