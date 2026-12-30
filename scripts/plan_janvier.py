#!/usr/bin/env python3
"""Série de relance (janvier 2027) : 7 jours, 3 comptes TikTok, 32 posts.

  Capteo      12:15 question du jour + 18:30 carrousel v3 (jusqu'ici publiés seulement en diaporama)
  chopper     19:00 question du jour, + 12:30 une vidéo GTA 6 encore jamais publiée, un jour sur deux
  giletjaune  21:00 question du jour

« ordre » est en pause ("paused": true dans planning["accounts"]) : il partageait le TikTok de Capteo.

Usage :
    python scripts/plan_janvier.py --start 2027-01-04 [--dry-run]
Relancer avec une autre date remplace la série encore à venir (clé "serie").
"""
import argparse
import json
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERIE = "relance-2027-01"
OFFSET = "+01:00"  # heure d'hiver jusqu'au 28/03/2027

# (id v3, 1re ligne de légende), un par jour à partir du lundi ; 100 (« ce week-end ») tombe le samedi.
CAROUSELS = [
    ("92", "Janvier : fais baisser tes factures avec ce prompt 🧾"),
    ("78", "4 techniques qui marchent mieux que les « codes secrets » ChatGPT 🚫"),
    ("89", "Tu cherches un job ? Fais relire ton CV par l'IA comme un recruteur 📄"),
    ("83", "Un SMS bizarre ? Colle ce prompt avant de cliquer 🛡️"),
    ("71", "4 prompts pour des résumés vraiment utiles ✂️"),
    ("100", "Ce week-end, montre ces 3 usages de l'IA à tes parents 📱"),
    ("93", "Avant ton prochain achat à plus de 100 €, demande ça à l'IA 🛒"),
]
GTA_VIDEOS = {  # jour de la série : (fichier, légende)
    0: ("gta6/v15.mp4", "GTA 5 ou GTA 6 : lequel est le meilleur ? 🤔\n\n💬 Commente 5 ou 6\n👉 Abonne-toi."),
    2: ("gta6/v17.mp4", "Lucia, première héroïne principale d'un GTA moderne 👑\n\n❤️ Like si t'es team Lucia\n👉 Abonne-toi."),
    4: ("gta6/v18.mp4", "Le saut en parachute de GTA 6 : ta note sur 10 ? 🪂\n\n💬 Ta note en commentaire\n👉 Abonne-toi."),
    6: ("gta6/v19.mp4", "Vice City, San Andreas, GTA 4, GTA 5 ou GTA 6 ? 🏆\n\n💬 Le meilleur de tous les temps, c'est lequel ?\n👉 Abonne-toi."),
}
GTA_TAGS = "\n\n#gta6 #gtavi #gta #rockstargames #pourtoi"
QUIZ_SLOT = {None: "12:15", "chopper": "19:00", "giletjaune": "21:00"}


def quiz_caption(q):
    return (f"{q['q'].replace('*', '')} 🤔\n\nA : {q['a']}\nB : {q['b']}\n\n"
            f"💬 Réponds A ou B en commentaire.\n👉 Abonne-toi : une question par jour.\n\n{q['tags']}")


def build(start):
    def at(day, hour):
        return f"{(start + timedelta(days=day)).isoformat()}T{hour}:00{OFFSET}"

    items = []
    quiz = json.loads((ROOT / "contenu" / "quiz.json").read_text(encoding="utf-8"))
    for account, slot in QUIZ_SLOT.items():
        for day, q in enumerate([q for q in quiz if q["account"] == account]):
            it = {"at": at(day, slot), "type": "video", "media": f"quiz/{q['id']}.mp4", "text": quiz_caption(q),
                  "ai_label": False, "cover_ms": 1000, "format": "question"}
            it.update({"account": account} if account else {"networks": ["tiktok"]})
            items.append(it)

    v3 = {}
    for f in sorted((ROOT / "contenu" / "v3").glob("*.json")):
        v3.update({c["id"]: c for c in json.loads(f.read_text(encoding="utf-8"))})
    for day, (cid, hook) in enumerate(CAROUSELS):
        body = v3[cid]["caption"].split("\n", 1)[1]
        items.append({"at": at(day, "18:30"), "type": "carousel", "media": f"t/{cid}", "text": f"{hook}\n{body}",
                      "hook": "v3", "networks": ["tiktok"]})
    for day, (media, text) in GTA_VIDEOS.items():
        items.append({"at": at(day, "12:30"), "type": "video", "media": media, "text": text + GTA_TAGS,
                      "account": "chopper", "ai_label": False, "cover_ms": 1500})
    return [{**it, "serie": SERIE} for it in items]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", required=True, help="premier jour, un lundi (AAAA-MM-JJ)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    path = ROOT / "planning.json"
    planning = json.loads(path.read_text(encoding="utf-8"))
    now = datetime.now().astimezone()
    kept = [it for it in planning["items"]
            if it.get("serie") != SERIE or datetime.fromisoformat(it["at"]) <= now]
    done = {it["media"] for it in kept if it.get("serie") == SERIE}
    new = [it for it in build(date.fromisoformat(args.start)) if it["media"] not in done]
    for it in sorted(new, key=lambda it: it["at"]):
        print(f"  {it['at'][:16]}  {it.get('account', 'capteo'):10}  {it['media']:18}  {it['text'].splitlines()[0]}")
    print(f"{len(new)} posts")
    if not args.dry_run:
        planning["items"] = sorted(kept + new, key=lambda it: datetime.fromisoformat(it["at"]))
        path.write_text(json.dumps(planning, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
                        newline="\r\n")  # fins de ligne Windows, comme le reste du fichier


if __name__ == "__main__":
    main()
