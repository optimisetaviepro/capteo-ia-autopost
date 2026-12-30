#!/usr/bin/env python3
"""Découpe une longue vidéo (YouTube, 16:9) en shorts verticaux 1080x1920 sous-titrés en français.

1. Transcription mot à mot (faster-whisper, en local), ou fichier .srt / .vtt fourni.
2. Repérage des passages forts : accroche, chiffres, mots forts, durée, et repère oral « TOP SHORT ».
3. Montage : silences coupés, cadrage 9:16 centré sur le visage (écran filmé = image entière sur fond flou),
   sous-titres incrustés avec le mot prononcé en couleur, volume normalisé.

Tout sort dans shorts/<nom de la vidéo>/ (hors git) :
    transcription.json   mots et horodatages (réutilisée au passage suivant)
    passages.json        passages retenus : début, fin, titre affiché. À corriger à la main puis relancer
    short-01.mp4 ...

Usage :
    pip install -r generator/requirements-shorts.txt     # une seule fois (+ ffmpeg)
    python generator/shorts.py video.mp4                 # tout d'un coup, 5 shorts
    python generator/shorts.py video.mp4 --analyse       # s'arrête à passages.json
    python generator/shorts.py video.mp4 --passages shorts/video/passages.json   # monte la sélection corrigée
    python generator/shorts.py video.mp4 --transcription sous-titres.srt --musique 2
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MUSIC = ROOT / "contenu" / "giletjaune" / "music"
FONT = ROOT / "generator" / "fonts" / "Inter-ExtraBold.otf"
W, H, FPS = 1080, 1920, 30
ACCENT = "&H00D4FF&"      # #FFD400 au format ASS (bleu, vert, rouge)
SILENCE = 0.7             # au-delà, le blanc entre deux mots est coupé
PAUSE = 1.0               # au-delà, une nouvelle phrase commence même sans ponctuation
FACE_MIN = 0.14           # hauteur du visage / image : en dessous, c'est une vignette caméra, pas un plan visage

MARKER = re.compile(r"\btop[\s,.!-]*shorts?\b", re.I)
STRONG = re.compile(
    r"\b(erreurs?|secrets?|jamais|personne|incroyable|résultats?|pièges?|perdus?|gagnés?|choqués?|vérité|zéro|pires?|"
    r"meilleure?s?|sauf que|problèmes?|premi[eè]re? (?:vente|commande|client)|impossible|gratuit|argent|budget|"
    r"attention|interdit|raté|échec|surpris|en vrai|à la fin|100 ?%)", re.I)
NUMBER = re.compile(r"\d|\b(?:cent|cents|mille|euros?|pour ?cent)\b|€|%", re.I)
WEAK_START = re.compile(r"^(?:donc|et|mais|du coup|voilà|euh|bah|ben|alors|ensuite|après|il|elle|ils|elles|ça|ce|lui)\b", re.I)
FILLER = re.compile(r"\b(?:abonne[sz]?|likes?|pouce bleu|cloche|sponsor\w*|code promo|bienvenue|bonjour|salut)\b", re.I)


# ---------- Transcription ----------

def merge_tokens(tokens):
    """Recolle ce que Whisper sépare : « l » + « 'outil », « 250 » + « € », « quoi » + « ? »."""
    words = []
    for text, start, end in tokens:
        clean = text.strip()
        if not clean:
            continue
        glued = not text.startswith(" ") or not re.search(r"\w", clean)
        if words and glued and start - words[-1]["fin"] < SILENCE:
            sep = "\u00a0" if re.match(r"[?!:;€%»]", clean) else ""
            words[-1]["mot"] += sep + clean
            words[-1]["fin"] = end
        else:
            words.append({"mot": clean, "debut": start, "fin": end})
    return words


def transcribe(video, model_name):
    from faster_whisper import WhisperModel
    print(f"Transcription ({model_name})...")
    model = WhisperModel(model_name, device="auto", compute_type="int8")
    segments, _ = model.transcribe(str(video), language="fr", word_timestamps=True, vad_filter=True)
    return merge_tokens((w.word, w.start, w.end) for s in segments for w in s.words)


def read_subtitles(path):
    """.srt / .vtt : le temps de chaque réplique est réparti entre ses mots selon leur longueur."""
    stamp = r"(?:(\d+):)?(\d+):(\d+)[.,](\d+)"
    secs = lambda g: int(g[0] or 0) * 3600 + int(g[1]) * 60 + int(g[2]) + float("0." + g[3])
    words = []
    for block in re.split(r"\n\s*\n", path.read_text(encoding="utf-8-sig").replace("\r", "")):
        m = re.search(stamp + r"\s*-->\s*" + stamp, block)
        if not m:
            continue
        start, end = secs(m.groups()[:4]), secs(m.groups()[4:])
        text = re.sub(r"<[^>]+>", "", block[m.end():].split("\n", 1)[-1])
        tokens = re.sub(r"\s+([?!:;€%»])", "\u00a0\\1", " ".join(text.split())).split(" ")
        weight = sum(len(t) + 1 for t in tokens)
        t = start
        for tok in filter(None, tokens):
            d = (end - start) * (len(tok) + 1) / weight
            words.append({"mot": tok, "debut": round(t, 3), "fin": round(t + d, 3)})
            t += d
    return words


# ---------- Passages forts ----------

def sentences(words):
    out, cur = [], []
    for i, w in enumerate(words):
        cur.append(w)
        gap = words[i + 1]["debut"] - w["fin"] if i + 1 < len(words) else 99
        if re.search(r"[.?!…][»\"]?$", w["mot"]) or gap > PAUSE:
            out.append({"texte": " ".join(x["mot"] for x in cur), "debut": cur[0]["debut"], "fin": cur[-1]["fin"],
                        "mots": len(cur)})
            cur = []
    return out


def score(group, marked):
    first, text = group[0]["texte"], " ".join(s["texte"] for s in group)
    dur = group[-1]["fin"] - group[0]["debut"]
    why, pts = [], 0.0

    def add(value, reason):
        nonlocal pts
        pts += value
        why.append(f"{reason} ({value:+.1f})")

    if marked:
        add(10, "repère TOP SHORT")
    if "?" in first:
        add(2, "question en accroche")
    if NUMBER.search(first):
        add(1.5, "chiffre en accroche")
    if STRONG.search(first):
        add(2, "mot fort en accroche")
    strong = {m.lower() for m in STRONG.findall(text)}
    if strong:
        add(min(3, 0.75 * len(strong)), "mots forts : " + ", ".join(sorted(strong)))
    if len(NUMBER.findall(text)) >= 2:
        add(1, "chiffres")
    if STRONG.search(group[-1]["texte"]) or group[-1]["texte"].rstrip().endswith("!"):
        add(1, "chute")
    if WEAK_START.match(first):
        add(-2, "début qui dépend de la phrase d'avant")
    if FILLER.search(text):
        add(-3, "salutations, promo ou appel à s'abonner")
    if sum(s["mots"] for s in group) / dur < 1.6:
        add(-1.5, "débit lent")
    if 20 <= dur <= 40:
        add(1, "durée idéale")
    return pts, why


def find_passages(words, count, dmin, dmax):
    sents = sentences(words)
    is_marker = [bool(MARKER.search(s["texte"])) and s["mots"] <= 4 for s in sents]
    found = []
    for i in range(len(sents)):
        for j in range(i, len(sents)):
            if is_marker[j] or sents[j]["fin"] - sents[i]["debut"] > dmax:
                break
            if sents[j]["fin"] - sents[i]["debut"] < dmin:
                continue
            pts, why = score(sents[i:j + 1], j + 1 < len(sents) and is_marker[j + 1])
            found.append((pts, i, j, why))
    found.sort(key=lambda c: (-c[0], c[1]))
    kept = []
    for c in found:
        if len(kept) < count and all(c[2] < k[1] or c[1] > k[2] for k in kept):
            kept.append(c)
    return [{"debut": round(sents[i]["debut"], 2), "fin": round(sents[j]["fin"], 2), "titre": "",
             "score": round(pts, 1), "raisons": why, "texte": " ".join(s["texte"] for s in sents[i:j + 1])}
            for pts, i, j, why in kept]


# ---------- Cadrage ----------

def probe(video):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height:stream_side_data=rotation:format=duration", "-of", "json", str(video)],
                         check=True, capture_output=True, text=True).stdout
    info = json.loads(out)
    st = info["streams"][0]
    w, h = st["width"], st["height"]
    if any(abs(int(d.get("rotation", 0))) % 180 == 90 for d in st.get("side_data_list", [])):
        w, h = h, w
    return w, h, float(info["format"]["duration"])


def scene_cuts(video, start, end):
    log = subprocess.run(["ffmpeg", "-hide_banner", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(video),
                          "-an", "-vf", "scale=480:-2,select='gt(scene,0.3)',showinfo", "-f", "null", "-"],
                         check=True, capture_output=True, text=True, encoding="utf-8", errors="replace").stderr
    return [start + float(t) for t in re.findall(r"pts_time:([\d.]+)", log)]


def faces(video, start, end, size):
    """Centre du plus grand visage, 4 fois par seconde : [(t, x, y, hauteur)] en fraction de l'image, None si absent."""
    import cv2
    import numpy as np
    w = 640
    h = round(w * size[1] / size[0] / 2) * 2
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}",
                          "-i", str(video), "-an", "-vf", f"fps=4,scale={w}:{h},format=gray", "-f", "rawvideo", "-"],
                         check=True, capture_output=True).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, h, w)
    detector = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    out = []
    for i, f in enumerate(frames):
        found = detector.detectMultiScale(f, 1.1, 6, minSize=(h // 12, h // 12))
        best = max(found, key=lambda r: r[2], default=None)
        out.append((i / 4, None if best is None else
                    ((best[0] + best[2] / 2) / w, (best[1] + best[3] / 2) / h, best[3] / h)))
    return out


def framing(samples, size):
    """Filtre ffmpeg d'un plan : recadrage qui suit le visage, ou image entière sur fond flou."""
    iw, ih = size
    if iw / ih <= W / H + 0.01:
        return "plein", f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}"
    seen = [(t, f) for t, f in samples if f]
    median = lambda v: sorted(v)[len(v) // 2]
    if not seen or len(seen) < 0.4 * len(samples) or median([f[2] for _, f in seen]) < FACE_MIN:
        return "écran", (f"split[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
                         f"boxblur=30:3,eq=brightness=-0.15[bg];[b]scale={W}:-2[fg];[bg][fg]overlay=0:(H-h)/2")
    cw = round(ih * W / H / 2) * 2
    clamp = lambda x: min(max(x * iw - cw / 2, 0), iw - cw)
    xs = [clamp(f[0]) for _, f in seen]
    if max(xs) - min(xs) < 0.25 * cw:              # visage stable : cadre fixe, aucun tremblement
        x = f"{median(xs):.0f}"
    else:                                          # visage mobile : trajectoire lissée sur 1,5 s, un point par seconde
        smooth = lambda t: median([clamp(f[0]) for s, f in seen if abs(s - t) <= 0.75]
                                  or [clamp(min(seen, key=lambda k: abs(k[0] - t))[1][0])])
        pts = [(t, smooth(t)) for t in range(int(samples[-1][0]) + 2)]
        x = f"{pts[-1][1]:.0f}"
        for (t0, x0), (t1, x1) in reversed(list(zip(pts, pts[1:]))):
            x = f"if(lt(t,{t1}),{x0:.0f}+({x1 - x0:.0f})*(t-{t0}),{x})"
    return "visage", f"crop={cw}:{ih}:'{x}':0,scale={W}:{H}"


# ---------- Sous-titres ----------

def ass_time(t):
    cs = max(0, round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def ass_text(s):
    return s.replace("\\", "/").replace("{", "(").replace("}", ")")


def subtitle_groups(words):
    groups, cur = [], []
    for i, w in enumerate(words):
        cur.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        size = sum(len(x["mot"]) + 1 for x in cur)
        if (nxt is None or len(cur) >= 4 or size + len(nxt["mot"]) > 20
                or re.search(r"[.,?!:;…]$", w["mot"]) or nxt["debut"] - w["fin"] > 0.4):
            groups.append(cur)
            cur = []
    return groups


def write_ass(path, words, title, total):
    # Zone sûre : TikTok, Reels et Shorts recouvrent environ 370 px en bas et 120 px à droite.
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "WrapStyle: 0",
        "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding",
        "Style: Mots,Inter ExtraBold,88,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,0,0,0,0,100,100,-1,0,1,9,3,2,"
        "120,120,470,1",
        "Style: Titre,Inter ExtraBold,62,&H00FFFFFF,&H00FFFFFF,&H000D0D0D,&H000D0D0D,0,0,0,0,100,100,-1,0,3,18,0,8,"
        "120,120,230,1",
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    if title:
        lines.append(f"Dialogue: 1,{ass_time(0)},{ass_time(min(4, total))},Titre,,0,0,0,,{ass_text(title)}")
    groups = subtitle_groups(words)
    for g, group in enumerate(groups):
        limit = groups[g + 1][0]["debut"] if g + 1 < len(groups) else total
        stop = min(group[-1]["fin"] + 0.3, limit)
        for i, w in enumerate(group):
            start = w["debut"]
            end = group[i + 1]["debut"] if i + 1 < len(group) else stop
            if ass_time(end) <= ass_time(start):
                continue
            text = " ".join(f"{{\\c{ACCENT}}}{ass_text(x['mot'])}{{\\c&HFFFFFF&}}" if x is w else ass_text(x["mot"])
                            for x in group)
            lines.append(f"Dialogue: 0,{ass_time(start)},{ass_time(end)},Mots,,0,0,0,,{text}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------- Montage ----------

def keep_ranges(words, duration):
    """Intervalles à garder : les blancs de plus de SILENCE secondes sautent."""
    ranges = [[max(0, words[0]["debut"] - 0.1), words[0]["fin"]]]
    for w in words[1:]:
        if w["debut"] - ranges[-1][1] > SILENCE:
            ranges[-1][1] += 0.2
            ranges.append([w["debut"] - 0.12, w["fin"]])
        else:
            ranges[-1][1] = max(ranges[-1][1], w["fin"])
    ranges[-1][1] = min(duration, ranges[-1][1] + 0.35)
    return ranges


def render(video, size, duration, words, passage, out, music):
    chosen = [w for w in words if passage["debut"] - 0.05 <= w["debut"] < passage["fin"]]
    if not chosen:
        sys.exit(f"Aucun mot entre {passage['debut']} et {passage['fin']} s : vérifier passages.json")
    pieces, clock, timed = [], 0.0, []
    for a, b in keep_ranges(chosen, duration):
        cuts = [c for c in scene_cuts(video, a, b) if a + 0.3 < c < b - 0.3]
        edges = [a, *cuts, b]
        for s, e in zip(edges, edges[1:]):
            d = max(1, int((e - s) * FPS + 0.01)) / FPS
            kind, vf = framing(faces(video, s, e, size), size)
            pieces.append({"src": s, "dur": d, "kind": kind, "vf": vf, "in": s == a, "out": e == b})
            for w in chosen:
                if s <= w["debut"] < e:
                    begin = clock + w["debut"] - s
                    timed.append({"mot": w["mot"], "debut": begin, "fin": begin + w["fin"] - w["debut"]})
            clock += d
    cmd = ["ffmpeg", "-y", "-loglevel", "error"]
    graph = ""
    for i, p in enumerate(pieces):
        cmd += ["-ss", f"{max(0, p['src'] - 0.001):.3f}", "-t", f"{p['dur'] + 0.1:.3f}", "-i", str(video.resolve())]
        fades = ",afade=t=in:d=0.01" * p["in"] + f",afade=t=out:st={p['dur'] - 0.01:.3f}:d=0.01" * p["out"]
        # Étiquettes propres à chaque plan : le fond flou utilise [a], [b], [bg], [fg].
        vf = re.sub(r"\[(a|b|bg|fg)\]", rf"[\g<1>{i}]", p["vf"])
        graph += (f"[{i}:v]setpts=PTS-STARTPTS,{vf},setsar=1,fps={FPS},tpad=stop_mode=clone:stop_duration=0.2,"
                  f"trim=end_frame={round(p['dur'] * FPS)},format=yuv420p[v{i}];"
                  f"[{i}:a]asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo,apad,"
                  f"atrim=end={p['dur']:.5f}{fades}[a_{i}];")
    n = len(pieces)
    graph += "".join(f"[v{i}][a_{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=1[cv][ca];"
    graph += "[cv]ass=sous-titres.ass:fontsdir=.[v];[ca]loudnorm=I=-14:TP=-1.5:LRA=11[voix]"
    if music:
        cmd += ["-stream_loop", "-1", "-i", str(MUSIC / f"m{music}.wav")]
        graph += (f";[{n}:a]aresample=48000,volume=0.12,afade=t=in:d=0.3,afade=t=out:st={max(0, clock - 1):.2f}:d=1[mus]"
                  ";[voix][mus]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.9[aud]")
    cmd += ["-filter_complex", graph, "-map", "[v]", "-map", "[aud]" if music else "[voix]", "-t", f"{clock:.3f}",
            "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-movflags", "+faststart", str(out.resolve())]
    with tempfile.TemporaryDirectory() as tmp:     # noms relatifs : évite l'échappement de « C:\ » dans le filtre ass
        shutil.copy(FONT, tmp)
        write_ass(Path(tmp) / "sous-titres.ass", timed, passage.get("titre", ""), clock)
        subprocess.run(cmd, check=True, cwd=tmp)
    kinds = ", ".join(dict.fromkeys(p["kind"] for p in pieces))
    print(f"  {out.name} : {clock:.1f} s, {n} plan(s) ({kinds}), {out.stat().st_size / 1e6:.1f} Mo")


def main():
    ap = argparse.ArgumentParser(description="Découpe une vidéo en shorts verticaux sous-titrés")
    ap.add_argument("video", type=Path)
    ap.add_argument("--transcription", type=Path, help="fichier .srt ou .vtt (sinon transcription automatique)")
    ap.add_argument("--modele", default="small", help="modèle Whisper : small, medium, large-v3 (plus lent, plus juste)")
    ap.add_argument("--nb", type=int, default=5, help="nombre maximum de shorts")
    ap.add_argument("--min", type=float, default=15, help="durée minimale en secondes")
    ap.add_argument("--max", type=float, default=50, help="durée maximale en secondes")
    ap.add_argument("--passages", type=Path, help="passages.json corrigé à la main")
    ap.add_argument("--analyse", action="store_true", help="s'arrêter après passages.json")
    ap.add_argument("--musique", type=int, choices=[1, 2, 3, 4], help="fond musical libre de droits (contenu/giletjaune/music)")
    ap.add_argument("--sortie", type=Path, default=ROOT / "shorts")
    a = ap.parse_args()
    if not a.video.is_file():
        sys.exit(f"Vidéo introuvable : {a.video}")
    out = a.sortie / re.sub(r"[^\w-]+", "-", a.video.stem).strip("-")
    out.mkdir(parents=True, exist_ok=True)
    cache = out / "transcription.json"
    if a.transcription:
        words = read_subtitles(a.transcription)
    elif cache.exists() and cache.stat().st_mtime > a.video.stat().st_mtime:
        words = json.loads(cache.read_text(encoding="utf-8"))
        print("Transcription déjà faite : réutilisée (supprimer transcription.json pour la refaire)")
    else:
        words = transcribe(a.video, a.modele)
    if not words:
        sys.exit("Aucune parole trouvée")
    cache.write_text(json.dumps(words, ensure_ascii=False, indent=0), encoding="utf-8")

    if a.passages:
        passages = json.loads(a.passages.read_text(encoding="utf-8"))
    else:
        passages = find_passages(words, a.nb, a.min, a.max)
        if not passages:
            sys.exit(f"Aucun passage de {a.min:.0f} à {a.max:.0f} s : ajuster --min / --max")
        (out / "passages.json").write_text(json.dumps(passages, ensure_ascii=False, indent=2), encoding="utf-8")
    for i, p in enumerate(passages, 1):
        print(f"{i}. {p['debut']:.1f} à {p['fin']:.1f} s, score {p.get('score', '-')} : {p.get('texte', '')[:90]}")
    if a.analyse:
        return
    *size, duration = probe(a.video)
    for i, p in enumerate(passages, 1):
        render(a.video, size, duration, words, p, out / f"short-{i:02d}.mp4", a.musique)


if __name__ == "__main__":
    main()
