#!/usr/bin/env python3
"""Baut static/index.html (v3, Quellordner src3) und zum Vergleich static/v2.html (alte Oberfläche, Quellordner src; wird nicht ausgeliefert)."""
import os
H = os.path.dirname(os.path.abspath(__file__))
r = lambda p: open(os.path.join(H, p), encoding="utf-8").read()
head = r("head.html").replace("</style>\n\n", "</style>\n", 1)
import base64, glob
# Schriften direkt einbetten (keine Verbindung zu Google Fonts; Lizenz: SIL OFL, siehe src/fonts)
faces = []
for f in sorted(glob.glob(os.path.join(H, "src", "fonts", "*.woff2"))):
    n = os.path.basename(f)
    fam = "Literata" if n.startswith("literata") else "IBM Plex Sans"
    w = n.split("-")[-2]
    faces.append("@font-face{font-family:'%s';font-style:normal;font-weight:%s;font-display:swap;src:url(data:font/woff2;base64,%s) format('woff2')}"
                 % (fam, w, base64.b64encode(open(f, "rb").read()).decode()))
fontcss = "<style>\n" + "\n".join(faces) + "\n</style>\n"
html = (head + fontcss + "<style>\n" + r("src/extra.css") + "</style>\n" + r("src/body.html") +
        "<script>\n" + r("src/app.js") + "\n" + r("src/lac.js") + "</script>\n</body></html>\n")
os.makedirs(os.path.join(H, "static"), exist_ok=True)
open(os.path.join(H, "static", "v2.html"), "w", encoding="utf-8").write(html)
print("static/v2.html", len(html), "Bytes")

# ---- v3 (seit 16.12.2026 die Hauptoberfläche): eigener Quellordner src3, eigene Schriften (Jost, Spectral; SIL OFL)
S3 = os.path.join(H, "src3")
if os.path.isdir(S3):
    r3 = lambda p: open(os.path.join(S3, p), encoding="utf-8").read()
    faces3 = []
    for f in sorted(glob.glob(os.path.join(S3, "fonts", "*.woff2"))):
        n = os.path.basename(f); parts = n[:-6].split("-")        # jost-latin-400-normal
        fam = {"jost": "Jost", "spectral": "Spectral"}[parts[0]]
        faces3.append("@font-face{font-family:'%s';font-style:%s;font-weight:%s;font-display:swap;src:url(data:font/woff2;base64,%s) format('woff2')}"
                      % (fam, parts[3], parts[2], base64.b64encode(open(f, "rb").read()).decode()))
    js3 = "".join(r3(p) + "\n" for p in ("app.js", "lac.js", "para.js", "werk.js", "home.js", "lists.js", "panel.js", "shell.js", "v31.js") if os.path.isfile(os.path.join(S3, p)))
    html3 = (r3("head.html") + "<style>\n" + "\n".join(faces3) + "\n</style>\n<style>\n" + r3("legacy.css") + "\n" + r3("theme.css") + "</style>\n" + r3("body.html") +
             "<script>\n" + js3 + "</script>\n</body></html>\n")
    open(os.path.join(H, "static", "index.html"), "w", encoding="utf-8").write(html3)
    print("static/index.html", len(html3), "Bytes")
