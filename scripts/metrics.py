#!/usr/bin/env python3
"""Relève les statistiques des posts publiés via Buffer et écrit le tableau de bord des tests.

Chaque post publié est relié à son élément de planning.json par l'URL de son média, ce qui donne
ses caractéristiques de test : compte, format, créneau, réseau, version d'accroche (v1 / v2 / v3), label IA.
Tous les comptes de planning.json sont lus : Capteo (Instagram et TikTok) et les comptes de "accounts".

Sorties (dans stats/) :
    posts.csv     une ligne par post publié, avec ses statistiques
    RAPPORT.md    bilan par compte, meilleurs posts et comparaison de chaque test A/B

Usage :
    BUFFER_API_KEY=... python scripts/metrics.py [--since 2026-10-01]

Les statistiques Buffer sont rafraîchies une fois par jour : un post de moins de 36 h est marqué
« trop récent » et exclu des comparaisons.
"""
import argparse
import csv
import json
import os
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from schedule import BufferError, gql, iso, norm, on_network, parse_utc  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "stats"
METRICS = ["views", "reach", "reactions", "comments", "shares", "saves", "follows", "averageTimeWatched"]
MIN_AGE = timedelta(hours=36)
SINCE = "2026-10-01"  # premier post de l'automatisation
MAIN = "capteo"
NO_VIEWS = 5  # sous ce seuil, le post n'a pas été distribué par le réseau

QUERY = """
query($input: PostsInput!, $after: String) {
  posts(first: 100, after: $after, input: $input) {
    edges { node { id sentAt channelId channelService text assets { source type } metrics { type value } } }
    pageInfo { hasNextPage endCursor }
  }
}"""


def media_key(url):
    """'.../media/c/24/1.png' -> 'c/24' ; '.../media/v/01-nova.mp4' -> 'v/01-nova.mp4'."""
    if "/media/" not in url:
        return None
    rel = url.split("/media/", 1)[1]
    return rel.rsplit("/", 1)[0] if rel.startswith(("c/", "t/")) else rel


def fetch(api_key, org_id, start):
    after, posts = None, []
    while True:
        data = gql(api_key, QUERY, {"after": after, "input": {
            "organizationId": org_id,
            "filter": {"status": ["sent"], "dueAt": {"start": iso(start)}},
        }})["posts"]
        posts += [e["node"] for e in data["edges"] or []]
        if not data["pageInfo"]["hasNextPage"]:
            return posts
        after = data["pageInfo"]["endCursor"]


def paris(dt):
    """Heure de Paris (heure d'été jusqu'au 25/10/2026), suffisante pour classer les créneaux."""
    return dt + timedelta(hours=2 if dt < datetime(2026, 10, 25, 1, tzinfo=timezone.utc) else 1)


def channel_accounts(planning):
    """{channel_id: [comptes]} : Capteo d'abord, puis les comptes secondaires (deux comptes peuvent partager un channel)."""
    out = defaultdict(list)
    for cid in (planning["channel_id"], planning.get("tiktok_channel_id")):
        if cid:
            out[cid].append(MAIN)
    for name, acc in planning.get("accounts", {}).items():
        out[acc["channel_id"]].append(name)
    return out


def style(it):
    """Format détaillé : la clé "format" du planning, sinon déduit du dossier du média."""
    if it.get("format"):
        return it["format"]
    media = it.get("media", "")
    for prefix, name in (("gj/x/q", "question"), ("gj/x/f", "face-à-face"), ("gj/x/", "extrait"),
                         ("gj/v/", "photo + message"), ("gta6-live/", "clip de live")):
        if media.startswith(prefix):
            return name
    return it.get("type", "inconnu")


def index_planning(planning):
    """Éléments du planning par (réseau, compte, média) et par (réseau, compte, début du texte)."""
    index = defaultdict(list)
    networks = {name: acc["network"] for name, acc in planning.get("accounts", {}).items()}
    for it in planning["items"]:
        account = it.get("account")
        nets = [networks.get(account)] if account else [n for n in ("tiktok", "instagram") if on_network(n, it)]
        for net in nets:
            index[(net, account or MAIN, "media", it["media"])].append(it)
            if norm(it.get("text")):
                index[(net, account or MAIN, "text", norm(it["text"]))].append(it)
    return index


def find_item(post, index, accounts, sent):
    """Élément publié : par URL du média, sinon par texte (TikTok ne renvoie pas toujours l'URL).
    Un même média ou texte peut servir plusieurs fois : on garde la date prévue la plus proche."""
    src = (post.get("assets") or [{}])[0].get("source") or ""
    for kind, value in (("media", media_key(src)), ("text", norm(post["text"]))):
        found = [it for a in accounts for it in index.get((post["channelService"], a, kind, value), [])] if value else []
        if found:
            return min(found, key=lambda it: abs(datetime.fromisoformat(it["at"]) - sent))
    return None


def rows_from(posts, planning, now):
    owners, index = channel_accounts(planning), index_planning(planning)
    rows = []
    for p in posts:
        accounts = owners.get(p["channelId"])
        if not accounts:
            continue
        assets = p.get("assets") or [{}]
        sent = parse_utc(p["sentAt"])
        it = find_item(p, index, accounts, sent)
        planned = it is not None
        if not it:  # post fait à la main : format déduit des médias
            kind = "video" if assets[0].get("type") == "video" else "carousel" if len(assets) > 1 else "image"
            it = {"type": kind, "format": f"{kind} (à la main)"}
        m = {x["type"]: x["value"] for x in p.get("metrics") or []}
        rows.append({
            "date": paris(sent).strftime("%Y-%m-%d"),
            "heure": paris(sent).strftime("%H:%M"),
            "creneau": f"{paris(sent).hour}h",
            "compte": it.get("account") or accounts[0],
            "reseau": p["channelService"],
            "format": style(it),
            "media": it.get("media", ""),
            "accroche": it.get("hook", "v1") if planned and it.get("type") == "carousel" and not it.get("account") else "",
            "label_ia": "" if not planned or it.get("type") != "video" else ("oui" if it.get("ai_label", True) else "non"),
            "mur": "trop récent" if now - sent < MIN_AGE else "",
            "titre": (p["text"] or "").strip().split("\n")[0][:70],
            **{k: m.get(k) or 0 for k in METRICS},
        })
    rows.sort(key=lambda r: (r["date"], r["heure"]), reverse=True)
    return rows


def avg(rows, key):
    return sum(r[key] for r in rows) / len(rows) if rows else 0


def median(rows, key):
    return statistics.median(r[key] for r in rows) if rows else 0


def cell(text):
    """Un « | » dans un titre casserait le tableau Markdown."""
    return str(text).replace("|", "/")


def compare(rows, field, title, network=None):
    sel = [r for r in rows if r[field] and not r["mur"] and (network is None or r["reseau"] == network)]
    groups = defaultdict(list)
    for r in sel:
        groups[r[field]].append(r)
    if len(groups) < 2:
        return f"### {title}\n\nPas encore assez de données (il faut 2 variantes avec des posts de plus de 36 h).\n"
    lines = [f"### {title}", "",
             "| Variante | Posts | Vues méd. | Vues moy. | Réactions moy. | Partages moy. | Visionnage moy. (s) |",
             "|---|---|---|---|---|---|---|"]
    # Les variantes de 5 posts et plus d'abord : les autres ne permettent pas de conclure.
    ranked = sorted(groups.items(), key=lambda kv: (len(kv[1]) < 5, -median(kv[1], "views"), -avg(kv[1], "views")))
    for name, g in ranked:
        lines.append(f"| {name} | {len(g)} | {median(g, 'views'):.0f} | {avg(g, 'views'):.0f} | {avg(g, 'reactions'):.1f} | "
                     f"{avg(g, 'shares'):.1f} | {avg(g, 'averageTimeWatched'):.1f} |")
    best, second = ranked[0], ranked[1]
    if min(len(best[1]), len(second[1])) >= 5:
        verdict = f"**Gagnant provisoire : {best[0]}**"
    else:
        verdict = f"Tendance : {best[0]} devant, mais moins de 5 posts par variante — attendre avant de conclure."
    return "\n".join(lines) + f"\n\n{verdict}\n"


def report(rows, now, planning):
    ok = [r for r in rows if not r["mur"]]
    out = [f"# Tableau de bord des tests — {paris(now):%d/%m/%Y %H:%M}", "",
           f"{len(rows)} posts publiés relevés, {len(ok)} assez anciens (> 36 h) pour être comparés.",
           "Classement par vues **médianes** : un seul post viral ne fausse pas la comparaison.", "",
           "## Tous les comptes", "",
           f"| Compte | Réseau | Posts | Vues méd. | Vues moy. | Vues totales | Réactions | Commentaires | Non distribués (< {NO_VIEWS} vues) | Dernier post |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    expected = [(MAIN, "tiktok"), (MAIN, "instagram")]
    expected += [(name, acc["network"]) for name, acc in planning.get("accounts", {}).items()]
    for name, net in expected:
        g = [r for r in ok if (r["compte"], r["reseau"]) == (name, net)]
        if not g:
            out.append(f"| {name} | {net} | 0 | – | – | – | – | – | – | aucun post relevé |")
            continue
        out.append(f"| {name} | {net} | {len(g)} | {median(g, 'views'):.0f} | {avg(g, 'views'):.0f} | "
                   f"{sum(r['views'] for r in g):.0f} | {sum(r['reactions'] for r in g):.0f} | "
                   f"{sum(r['comments'] for r in g):.0f} | {sum(r['views'] < NO_VIEWS for r in g)} | {g[0]['date']} |")
    out.append("")
    for name, net in expected:
        g = sorted([r for r in ok if (r["compte"], r["reseau"]) == (name, net)], key=lambda r: -r["views"])
        if not g:
            continue
        out += [f"## {name} ({net}) — top 5", "",
                "| Vues | Réac. | Partages | Format | Date | Titre |", "|---|---|---|---|---|---|"]
        out += [f"| {r['views']:.0f} | {r['reactions']:.0f} | {r['shares']:.0f} | {r['format']} | "
                f"{r['date']} {r['heure']} | {cell(r['titre'])} |" for r in g[:5]]
        out += ["", compare(g, "format", f"Formats — {name}"), compare(g, "creneau", f"Créneaux horaires — {name}")]
    out += ["## Tests A/B de Capteo", ""]
    capteo = [r for r in rows if r["compte"] == MAIN]
    for net, label in (("tiktok", "TikTok"), ("instagram", "Instagram")):
        if not any(r["reseau"] == net for r in capteo):
            continue
        out.append(compare(capteo, "accroche", f"Accroche v1 (définition) vs v2 (problème) vs v3 (valeur à enregistrer) — {label}", net))
        out.append(compare(capteo, "label_ia", f"Label « contenu IA » oui / non — vidéos {label}", net))
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default=SINCE, help="premier jour relevé (AAAA-MM-JJ)")
    args = ap.parse_args()
    api_key = os.getenv("BUFFER_API_KEY")
    if not api_key:
        sys.exit("BUFFER_API_KEY manquante")
    planning = json.loads((ROOT / "planning.json").read_text(encoding="utf-8"))
    now = datetime.now(timezone.utc)
    try:
        posts = fetch(api_key, planning["organization_id"], datetime.fromisoformat(args.since).replace(tzinfo=timezone.utc))
    except BufferError as e:
        sys.exit(str(e))
    rows = rows_from(posts, planning, now)
    OUT.mkdir(exist_ok=True)
    with open(OUT / "posts.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["date"])
        w.writeheader()
        w.writerows(rows)
    (OUT / "RAPPORT.md").write_text(report(rows, now, planning) + "\n", encoding="utf-8")
    print(f"{len(rows)} posts relevés -> stats/posts.csv, stats/RAPPORT.md")


if __name__ == "__main__":
    main()
