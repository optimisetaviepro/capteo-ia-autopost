#!/usr/bin/env python3
"""Vidéos « question du jour » : une question, deux réponses (A / B), une barre de temps.

Format repris des sondages publiés du 18 au 26/11/2026 (médiane d'environ 700 vues par post, contre 350 pour
les autres vidéos de débat). Leur script n'avait pas été versionné : celui-ci le remplace, pour tous les comptes.
Nouveauté : la barre de temps, pour allonger le visionnage (environ 2 s sur les premiers sondages).

Contenu : contenu/quiz.json ({"id", "account", "q", "a", "b", "tags", "bg"}).
  account = null (Capteo), "giletjaune", "ordre" ou "chopper" ; *mot* = surligné ;
  bg = image de media/gta6/ sans texte, pour GTA 6 (images officielles Rockstar déjà utilisées).
Sortie : media/quiz/<id>.mp4 (1080x1920, 8 s, musique de contenu/giletjaune/music, générée par code).

Usage :
    python generator/quiz.py                  # rend les vidéos absentes
    python generator/quiz.py --only gj01,ia02 # re-rend celles-là
"""
import argparse
import base64
import html
import json
import re
import subprocess
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
CONTENT = ROOT / "contenu" / "quiz.json"
OUT = ROOT / "media" / "quiz"
MUSIC = ROOT / "contenu" / "giletjaune" / "music"
W, H, DURATION = 1080, 1920, 8
BAR_Y, BAR_H, BAR_X, BAR_W = 1330, 22, 80, 830

# Nom affiché, couleur d'accent, couleur du texte posé sur l'accent, pied de page.
THEMES = {
    None: ("CAPTEO IA", "#c8f03c", "#0e0f12", "Abonne-toi : l'IA expliquée simplement"),
    "giletjaune": ("TEAM GILETS JAUNES", "#ffd400", "#0d0d0d", "Abonne-toi : une question par jour"),
    "ordre": ("TEAM ORDRE", "#1c7ce0", "#ffffff", "Abonne-toi : une question par jour"),
    "chopper": ("GTA 6 CHOPPER", "#ffcc00", "#0d0d0d", "Images Rockstar Games"),
}
FONTS = "https://fonts.googleapis.com/css2?family=Archivo:wght@600;800;900&display=swap"


def mark(s):
    s = re.sub(r"\*(.+?)\*", r"<em>\1</em>", html.escape(s, quote=False))
    return re.sub(r" ([?!:])", "\u00a0\\1", s)  # pas de « ? » seul en début de ligne


def background(item):
    """Image de fond : pleine page, ou bande centrale (y 300 à 1380, au-dessus des titres) des slides de carrousel GTA 6."""
    if not item.get("bg"):
        return ""
    f = ROOT / "media" / "gta6" / f"{item['bg']}.png"
    b64 = base64.b64encode(f.read_bytes()).decode()
    zoom = "" if item["bg"].startswith("c14/") else "transform:scale(1.78);transform-origin:50% 35.7%;"
    return (f'<img src="data:image/png;base64,{b64}" style="position:absolute;inset:0;width:{W}px;height:{H}px;{zoom}">'
            '<div style="position:absolute;inset:0;background:linear-gradient(rgba(8,9,12,.72),rgba(8,9,12,.5) 45%,rgba(8,9,12,.82))"></div>')


def page(item):
    name, accent, ink, foot = THEMES[item["account"]]
    n = len(item["q"])
    size = 118 if n <= 32 else 104 if n <= 44 else 92

    def answer(letter, text):
        return (f'<div class="ans"><b>{letter}</b><span>{html.escape(text, quote=False)}</span></div>')

    return f"""<!doctype html><html><head><meta charset="utf-8"><link rel="stylesheet" href="{FONTS}"><style>
* {{ margin:0; padding:0; box-sizing:border-box; }}
body {{ width:{W}px; height:{H}px; background:#0d0e12; color:#fff; font-family:'Archivo',sans-serif; position:relative; overflow:hidden; }}
.in {{ position:absolute; left:{BAR_X}px; width:{BAR_W}px; }}
.tag {{ top:190px; display:flex; gap:18px; align-items:center; font-weight:800; font-size:34px; }}
.tag i {{ font-style:normal; background:{accent}; color:{ink}; padding:12px 24px; border-radius:12px; }}
.q {{ top:290px; height:560px; display:flex; align-items:center; font-weight:900; font-size:{size}px; line-height:1.06; letter-spacing:-.03em; }}
.q em {{ font-style:normal; background:{accent}; color:{ink}; white-space:nowrap; padding:0 .12em; border-radius:.1em; }}
.ans {{ display:flex; align-items:center; gap:30px; background:#fff; color:#0d0e12; border-radius:28px; padding:28px 32px; margin-bottom:28px; min-height:180px; }}
.ans b {{ flex:none; width:104px; height:104px; border-radius:50%; background:{accent}; color:{ink}; font-size:62px; font-weight:900; display:flex; align-items:center; justify-content:center; }}
.ans span {{ font-size:50px; font-weight:800; line-height:1.1; }}
.track {{ top:{BAR_Y}px; height:{BAR_H}px; background:#3a3c44; }}
.cta {{ top:{BAR_Y + 46}px; font-size:44px; font-weight:900; color:{accent}; }}
.foot {{ top:{BAR_Y + 106}px; font-size:30px; font-weight:600; color:#c9cad1; }}
</style></head><body>{background(item)}
<div class="in tag"><i>{name}</i>Question du jour</div>
<div class="in q"><div>{mark(item['q'])}</div></div>
<div class="in" style="top:890px">{answer('A', item['a'])}{answer('B', item['b'])}</div>
<div class="in track"></div>
<div class="in cta">Réponds A ou B en commentaire</div>
<div class="in foot">{html.escape(foot, quote=False)}</div>
</body></html>"""


def encode(png, out, item, index):
    accent = THEMES[item["account"]][1].lstrip("#")
    graph = (f"[1:v]format=yuv420p[c];[0:v][c]overlay=x=0:y=0:shortest=1[base];"
             f"color=c=0x{accent}:s={BAR_W}x{BAR_H}:r=30:d={DURATION}[bar];"
             # Barre qui se vide : un cache gris glisse de droite à gauche sur la barre pleine.
             f"color=c=0x3a3c44:s={BAR_W}x{BAR_H}:r=30:d={DURATION}[mask];"
             f"[bar][mask]overlay=x='W-W*t/{DURATION}':y=0[timer];"
             f"[base][timer]overlay=x={BAR_X}:y={BAR_Y},format=yuv420p[v];"
             f"[2:a]afade=t=in:d=0.3,afade=t=out:st={DURATION - 1}:d=1,volume=0.8[a]")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error",
                    "-f", "lavfi", "-t", str(DURATION), "-i", f"color=c=black:s={W}x{H}:r=30",
                    "-loop", "1", "-framerate", "30", "-t", str(DURATION), "-i", str(png),
                    "-stream_loop", "-1", "-i", str(MUSIC / f"m{index % 4 + 1}.wav"),
                    "-filter_complex", graph, "-map", "[v]", "-map", "[a]", "-t", str(DURATION),
                    "-c:v", "libx264", "-preset", "medium", "-crf", "21", "-c:a", "aac", "-ar", "48000", "-b:a", "128k",
                    "-movflags", "+faststart", str(out)], check=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="ids à (re)rendre, séparés par des virgules")
    args = ap.parse_args()
    items = json.loads(CONTENT.read_text(encoding="utf-8"))
    todo = [(k, it) for k, it in enumerate(items)
            if (it["id"] in args.only.split(",") if args.only else not (OUT / f"{it['id']}.mp4").is_file())]
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p, tempfile.TemporaryDirectory() as tmp:
        browser = p.chromium.launch()
        pg = browser.new_page(viewport={"width": W, "height": H})
        for k, it in todo:
            pg.set_content(page(it), wait_until="networkidle")
            if not pg.evaluate("document.fonts.ready.then(() => document.fonts.check('900 40px Archivo'))"):
                raise SystemExit("police Archivo non chargée (Google Fonts injoignable ?)")
            if pg.evaluate("document.querySelector('.q > div').offsetHeight") > 560:
                raise SystemExit(f"{it['id']} : question trop longue pour le cadre")
            png = Path(tmp) / f"{it['id']}.png"
            pg.screenshot(path=str(png))
            encode(png, OUT / f"{it['id']}.mp4", it, k)
            print(f"  quiz {it['id']} : {it['q'].replace('*', '')}")
        browser.close()


if __name__ == "__main__":
    main()
