#!/usr/bin/env python3
"""Fabrique une vidéo 16:9 de test pour shorts.py : présentateur dessiné, plan d'écran, voix de synthèse française.

Usage :
    pip install -r generator/requirements-shorts.txt espeakng-loader pillow
    python generator/shorts_demo.py            # shorts/demo.mp4 + shorts/demo.srt (texte exact)
    python generator/shorts.py shorts/demo.mp4 --nb 2 --min 12
"""
import ctypes
import math
import subprocess
import wave

import espeakng_loader
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from shorts import FONT, ROOT

W, H, FPS = 1920, 1080, 30
OUT = ROOT / "shorts"
# (plan, pause après en secondes, phrase)
SCRIPT = [
    ("visage", 0.4, "Bonjour à tous et bienvenue dans cette nouvelle vidéo."),
    ("visage", 1.4, "Pensez à vous abonner, ça aide la chaîne."),
    ("visage", 0.3, "Est-ce qu'on peut lancer une boutique en ligne avec 250 euros ?"),
    ("visage", 1.3, "J'ai confié tout le budget à une intelligence artificielle, sans jamais toucher au clavier."),
    ("écran", 0.3, "Regardez l'écran : 40 euros pour le site, 60 euros pour les visuels."),
    ("écran", 0.3, "Le reste part dans la publicité, et c'est là que j'ai fait une erreur."),
    ("marche", 1.2, "Le résultat m'a vraiment surpris !"),
    ("marche", 1.5, "Top short."),
    ("marche", 0.4, "Ensuite, on passe à la suite de la journée, tranquillement."),
    ("marche", 0.5, "Il faut encore ranger le bureau et préparer la caméra pour demain."),
]


def speak(lib, text):
    chunks = []
    proto = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_short), ctypes.c_int, ctypes.c_void_p)

    def on_audio(data, n, _):
        if data and n:
            chunks.append(np.ctypeslib.as_array(data, (n,)).copy())
        return 0

    callback = proto(on_audio)
    lib.espeak_SetSynthCallback(callback)
    raw = text.encode()
    lib.espeak_Synth(raw, ctypes.c_size_t(len(raw) + 1), 0, 0, 0, 1, None, None)
    lib.espeak_Synchronize()
    audio = np.concatenate(chunks)
    loud = np.nonzero(np.abs(audio) > 200)[0]
    return audio[loud[0]:loud[-1]]


def presenter(t, x, mouth):
    im = Image.new("RGB", (W, H), (58, 66, 84))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 820, W, H), fill=(44, 38, 40))
    for i in range(5):
        d.rectangle((120 + i * 380, 160, 360 + i * 380, 420), fill=(76 + i * 14, 88, 118 - i * 12))
    y = 430 + 6 * math.sin(t * 2)
    d.rounded_rectangle((x - 300, y + 250, x + 300, H + 80), 120, fill=(255, 74, 28))
    d.rectangle((x - 65, y + 150, x + 65, y + 290), fill=(205, 158, 128))
    d.ellipse((x - 165, y - 215, x + 165, y + 60), fill=(52, 34, 26))
    d.ellipse((x - 150, y - 180, x + 150, y + 215), fill=(232, 188, 158))
    for s in (-1, 1):
        ex = x + s * 62
        d.ellipse((ex - 48, y - 48, ex + 48, y + 22), fill=(196, 150, 124))
        d.ellipse((ex - 32, y - 30, ex + 32, y + 12), fill=(245, 245, 245))
        d.ellipse((ex - 17, y - 28, ex + 17, y + 10), fill=(35, 24, 20))
        d.line((ex - 42, y - 62, ex + 42, y - 62), fill=(52, 34, 26), width=15)
    d.polygon(((x, y - 10), (x - 26, y + 78), (x + 26, y + 78)), fill=(214, 168, 138))
    d.ellipse((x - 24, y + 68, x + 24, y + 86), fill=(170, 118, 96))
    d.ellipse((x - 55, y + 122 - mouth * 6, x + 55, y + 138 + mouth * 34), fill=(120, 40, 40))
    return im


def screen(t):
    im = Image.new("RGB", (W, H), (244, 241, 234))
    d = ImageDraw.Draw(im)
    f = lambda size: ImageFont.truetype(str(FONT), size)
    d.rectangle((0, 0, W, 90), fill=(24, 24, 28))
    d.text((60, 22), "Budget de la boutique (exemple fictif)", font=f(40), fill="white")
    for i, (name, value) in enumerate((("Site", 40), ("Visuels", 60), ("Publicité", 150))):
        y = 220 + i * 240
        d.text((120, y), name, font=f(64), fill=(24, 24, 28))
        d.rectangle((620, y, 620 + value * 6 * min(1, t / 1.5), y + 90), fill=(255, 74, 28))
        d.text((1580, y), f"{value} €", font=f(64), fill=(24, 24, 28))
    return im


def main():
    OUT.mkdir(exist_ok=True)
    lib = ctypes.CDLL(espeakng_loader.get_library_path())
    data = espeakng_loader.get_data_path().encode()
    rate = lib.espeak_Initialize(1, 0, data, 0)
    if rate <= 0 or lib.espeak_SetVoiceByName(b"fr"):
        raise SystemExit("Voix française introuvable")
    lib.espeak_SetParameter(1, 155, 0)
    tracks, shots, srt, clock = [], [], [], 0.5
    tracks.append(np.zeros(rate // 2, np.int16))
    stamp = lambda t: f"{int(t // 3600):02d}:{int(t // 60) % 60:02d}:{int(t) % 60:02d},{int(t * 1000) % 1000:03d}"
    for i, (shot, pause, text) in enumerate(SCRIPT, 1):
        audio = speak(lib, text)
        end = clock + len(audio) / rate
        srt.append(f"{i}\n{stamp(clock)} --> {stamp(end)}\n{text}\n")
        tracks += [audio, np.zeros(int(pause * rate), np.int16)]
        clock = sum(map(len, tracks)) / rate
        shots.append((clock - pause / 2, shot))
    audio = np.concatenate(tracks)
    (OUT / "demo.srt").write_text("\n".join(srt), encoding="utf-8")
    with wave.open(str(OUT / "demo.wav"), "wb") as f:
        f.setnchannels(1), f.setsampwidth(2), f.setframerate(rate)
        f.writeframes(audio.tobytes())
    enc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
                            "-r", str(FPS), "-i", "-", "-i", str(OUT / "demo.wav"), "-c:v", "libx264", "-preset", "fast",
                            "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(OUT / "demo.mp4")],
                           stdin=subprocess.PIPE)
    since, previous = 0.0, None
    for n in range(int(clock * FPS)):
        t = n / FPS
        shot = next((s for end, s in shots if t < end), shots[-1][1])
        if shot != previous:
            since, previous = t, shot
        level = min(1, np.abs(audio[int(t * rate):int(t * rate) + rate // FPS].astype(float)).mean() / 4000)
        if shot == "écran":
            im = screen(t - since)
        else:                                   # assis à droite, puis marche de droite à gauche
            im = presenter(t, 1330 if shot == "visage" else max(520, 1330 - (t - since) * 260), level)
        enc.stdin.write(im.tobytes())
    enc.stdin.close()
    if enc.wait():
        raise SystemExit("Encodage impossible")
    print(f"shorts/demo.mp4 ({clock:.1f} s) + shorts/demo.srt")


if __name__ == "__main__":
    main()
