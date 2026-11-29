#!/usr/bin/env python3
"""Veille boursière : récupère les dernières actualités des entreprises suivies,
met à jour la page web (docs/) et envoie des alertes Telegram et ntfy.

Aucune dépendance externe : uniquement la bibliothèque standard de Python (3.11+).
Variables d'environnement facultatives :
  TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID  -> alertes Telegram
  NTFY_TOPIC                            -> alertes ntfy (canal ntfy.sh)
  NTFY_SERVER                           -> autre serveur ntfy (par défaut https://ntfy.sh)
  VEILLE_SANS_ALERTE=1                  -> ne rien envoyer (tests)
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import sys
import time
import tomllib
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

RACINE = Path(__file__).resolve().parent
FICHIER_CONFIG = RACINE / "config.toml"
FICHIER_ETAT = RACINE / "data" / "etat.json"
FICHIER_ARTICLES = RACINE / "docs" / "articles.json"
PARIS = ZoneInfo("Europe/Paris")
MAINTENANT = datetime.now(timezone.utc)
USER_AGENT = "Mozilla/5.0 (compatible; veille-boursiere/1.0; +https://github.com)"

LOCALES = {
    "fr": {"hl": "fr", "gl": "FR", "ceid": "FR:fr"},
    "en": {"hl": "en-US", "gl": "US", "ceid": "US:en"},
}


def log(*args):
    print(*args, flush=True)


# ───────────────────────── outils ─────────────────────────

def sans_accents(texte: str) -> str:
    texte = unicodedata.normalize("NFD", texte)
    return "".join(c for c in texte if unicodedata.category(c) != "Mn").lower()


def cle_titre(titre: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", sans_accents(titre)).strip()


def identifiant(entreprise: str, titre: str) -> str:
    return hashlib.sha1(f"{entreprise}|{cle_titre(titre)}".encode()).hexdigest()[:16]


def telecharger(url: str, data: bytes | None = None, entetes: dict | None = None, essais: int = 3) -> bytes:
    h = {"User-Agent": USER_AGENT}
    h.update(entetes or {})
    derniere = None
    for n in range(essais):
        try:
            req = urllib.request.Request(url, data=data, headers=h)
            with urllib.request.urlopen(req, timeout=25) as r:
                return r.read()
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            derniere = e
            code = getattr(e, "code", None)
            if code is not None and 400 <= code < 500 and code != 429:
                break
            time.sleep(2 * (n + 1))
    raise RuntimeError(f"échec de {url.split('?')[0]} : {derniere}")


def compiler_mots_cles(mots: list[str]) -> re.Pattern | None:
    morceaux = []
    for mot in mots:
        m = sans_accents(mot.strip())
        if not m:
            continue
        prefixe = m.endswith("*")
        m = re.sub(r"(\\ | )+", r"\\s+", re.escape(m.rstrip("*"))).replace("'", "['’]")
        morceaux.append(rf"\b{m}\w*" if prefixe else rf"\b{m}\b")
    if not morceaux:
        return None
    return re.compile("(" + "|".join(morceaux) + ")")


def mot_important(motif: re.Pattern | None, titre: str) -> str | None:
    if not motif:
        return None
    trouve = motif.search(sans_accents(titre))
    return trouve.group(0) if trouve else None


# ───────────────────────── Google Actualités ─────────────────────────

def lire_flux(xml_bytes: bytes, langue: str) -> list[dict]:
    racine = ET.fromstring(xml_bytes)
    articles = []
    for item in racine.iter("item"):
        titre = (item.findtext("title") or "").strip()
        lien = (item.findtext("link") or "").strip()
        if not titre or not lien.startswith("http"):
            continue
        source_el = item.find("source")
        source = (source_el.text or "").strip() if source_el is not None else ""
        if source and titre.endswith(" - " + source):
            titre = titre[: -len(" - " + source)].strip()
        try:
            date = parsedate_to_datetime(item.findtext("pubDate") or "")
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            date = MAINTENANT
        articles.append({
            "titre": html.unescape(titre),
            "source": html.unescape(source),
            "lien": lien,
            "date": date.astimezone(timezone.utc).isoformat(timespec="seconds"),
            "langue": langue,
        })
    return articles


def chercher(recherche: str, langue: str) -> list[dict]:
    loc = LOCALES[langue]
    q = urllib.parse.quote(f"{recherche} when:2d")
    url = (f"https://news.google.com/rss/search?q={q}"
           f"&hl={loc['hl']}&gl={loc['gl']}&ceid={urllib.parse.quote(loc['ceid'])}")
    return lire_flux(telecharger(url), langue)


# ───────────────────────── alertes ─────────────────────────

def url_page() -> str | None:
    depot = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" not in depot:
        return None
    proprio, nom = depot.split("/", 1)
    return f"https://{proprio.lower()}.github.io/{nom}/"


def envoyer_telegram(blocs: list[str]) -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        return
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    base = f"https://api.telegram.org/bot{token}"
    if not chat:
        try:
            maj = json.loads(telecharger(f"{base}/getUpdates"))
            for u in reversed(maj.get("result", [])):
                c = (u.get("message") or {}).get("chat") or {}
                if c.get("type") == "private":
                    chat = str(c["id"])
                    break
        except Exception as e:  # noqa: BLE001
            log("Telegram : impossible de trouver la conversation :", type(e).__name__)
        if not chat:
            log("Telegram : aucune conversation trouvée. Envoie /start à ton bot, "
                "ou ajoute le secret TELEGRAM_CHAT_ID.")
            return
    # Telegram limite un message à 4096 caractères : on regroupe les blocs.
    messages, courant = [], ""
    for b in blocs:
        if len(courant) + len(b) + 2 > 3900:
            if courant:
                messages.append(courant)
            courant = b[:3900]
        else:
            courant = f"{courant}\n\n{b}" if courant else b
    if courant:
        messages.append(courant)
    for texte in messages:
        corps = urllib.parse.urlencode({
            "chat_id": chat, "text": texte, "parse_mode": "HTML",
            "disable_web_page_preview": "true",
        }).encode()
        try:
            telecharger(f"{base}/sendMessage", data=corps, essais=2)
        except Exception as e:  # noqa: BLE001
            # Le message d'erreur contiendrait l'URL avec le token : on ne l'affiche pas.
            log("Telegram : envoi échoué (", type(e).__name__, "). Vérifie le token et le chat_id.")
            return
    log(f"Telegram : {len(messages)} message(s) envoyé(s)")


def envoyer_ntfy(notifs: list[dict]) -> None:
    sujet = os.environ.get("NTFY_TOPIC", "").strip()
    if not sujet:
        return
    serveur = os.environ.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
    page = url_page()
    envoyes = 0
    for n in notifs:
        corps = {
            "topic": sujet,
            "title": n["titre"][:250],
            "message": n["message"].encode()[:3800].decode(errors="ignore"),
            "tags": n.get("tags", ["newspaper"]),
            "priority": n.get("priorite", 3),
        }
        clic = n.get("clic") or page
        if clic:
            corps["click"] = clic
        if page:
            corps["actions"] = [{"action": "view", "label": "Ouvrir la veille", "url": page}]
        try:
            telecharger(serveur, data=json.dumps(corps).encode(),
                        entetes={"Content-Type": "application/json"}, essais=2)
            envoyes += 1
        except Exception as e:  # noqa: BLE001
            log("ntfy : envoi échoué :", e)
    if envoyes:
        log(f"ntfy : {envoyes} notification(s) envoyée(s)")


def heure_paris(iso: str) -> str:
    d = datetime.fromisoformat(iso).astimezone(PARIS)
    return d.strftime("%d/%m %Hh%M")


def preparer_alertes(nouveaux: dict[str, list[dict]], reglages: dict) -> tuple[list[str], list[dict]]:
    maxi = int(reglages.get("alertes_max_par_entreprise", 5))
    blocs, notifs = [], []
    for nom, arts in nouveaux.items():
        if not arts:
            continue
        arts = sorted(arts, key=lambda a: a["date"], reverse=True)
        montres, reste = arts[:maxi], len(arts) - maxi
        importants = sum(1 for a in arts if a.get("important"))
        entete = f"📰 <b>{html.escape(nom)}</b> · {len(arts)} nouvelle{'s' if len(arts) > 1 else ''} info{'s' if len(arts) > 1 else ''}"
        lignes = [entete]
        for a in montres:
            lignes.append(
                f"• <a href=\"{html.escape(a['lien'], quote=True)}\">{html.escape(a['titre'])}</a>"
                f" <i>({html.escape(a['source'] or '?')}, {heure_paris(a['date'])})</i>")
        if reste > 0:
            lignes.append(f"<i>… et {reste} autre{'s' if reste > 1 else ''} sur la page</i>")
        blocs.append("\n".join(lignes))
        notifs.append({
            "titre": f"{nom} · {len(arts)} nouvelle{'s' if len(arts) > 1 else ''} info{'s' if len(arts) > 1 else ''}",
            "message": "\n".join(f"• {a['titre']} ({a['source'] or '?'})" for a in montres)
                       + (f"\n… et {reste} autre(s)" if reste > 0 else ""),
            "clic": montres[0]["lien"] if len(montres) == 1 else None,
            "tags": ["rotating_light"] if importants else ["newspaper"],
            "priorite": 4 if importants else 3,
        })
    page = url_page()
    if blocs and page:
        blocs[-1] += f"\n\n🔎 <a href=\"{page}\">Toute la veille</a>"
    return blocs, notifs


# ───────────────────────── programme principal ─────────────────────────

def charger_json(chemin: Path, defaut):
    try:
        return json.loads(chemin.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return defaut


def main() -> int:
    config = tomllib.loads(FICHIER_CONFIG.read_text(encoding="utf-8"))
    reglages = config.get("reglages", {})
    entreprises = config.get("entreprise", [])
    if not entreprises:
        log("Aucune entreprise dans config.toml")
        return 1
    langues = [l for l in reglages.get("langues", ["fr", "en"]) if l in LOCALES] or ["fr"]
    motif = compiler_mots_cles(reglages.get("mots_cles_importants", []))
    jours = int(reglages.get("jours_conserves", 21))
    maxi = int(reglages.get("articles_max_par_entreprise", 120))
    age_alerte = timedelta(hours=float(reglages.get("alertes_age_max_heures", 24)))
    limite = MAINTENANT - timedelta(days=jours)

    etat = charger_json(FICHIER_ETAT, {})
    premiere_fois = not etat
    vus: dict[str, str] = etat.get("vus", {})
    connues: set[str] = set(etat.get("entreprises", []))

    ancien = charger_json(FICHIER_ARTICLES, {})
    stock: dict[str, list[dict]] = {e["nom"]: e.get("articles", []) for e in ancien.get("entreprises", [])}

    nouveaux_alerte: dict[str, list[dict]] = {}
    sortie, erreurs, total_nouveaux = [], 0, 0
    for ent in entreprises:
        nom = str(ent.get("nom", "")).strip()
        recherche = str(ent.get("recherche", "")).strip() or f'"{nom}"'
        if not nom:
            continue
        mode = str(ent.get("alertes", "importantes")).lower()
        recus = []
        for langue in langues:
            try:
                recus += chercher(recherche, langue)
            except Exception as e:  # noqa: BLE001
                erreurs += 1
                log(f"⚠ {nom} [{langue}] : {e}")
        existants = {a["id"]: a for a in stock.get(nom, [])}
        titres_vus = {cle_titre(a["titre"]) for a in existants.values()}
        frais = []
        for a in recus:
            a["id"] = identifiant(nom, a["titre"])
            cle = cle_titre(a["titre"])
            if a["id"] in existants or cle in titres_vus:
                continue
            titres_vus.add(cle)
            mot = mot_important(motif, a["titre"])
            a["important"] = bool(mot)
            if mot:
                a["mot"] = mot
            a["vu_le"] = MAINTENANT.isoformat(timespec="seconds")
            existants[a["id"]] = a
            if a["id"] not in vus:
                frais.append(a)
        # On garde les articles récents, les plus récents d'abord.
        garde = [a for a in existants.values() if datetime.fromisoformat(a["date"]) >= limite]
        garde.sort(key=lambda a: a["date"], reverse=True)
        garde = garde[:maxi]
        sortie.append({"nom": nom, "cours": ent.get("cours") or None, "alertes": mode, "articles": garde})
        total_nouveaux += len(frais)

        entreprise_neuve = nom not in connues
        if not premiere_fois and not entreprise_neuve and mode != "aucune":
            a_signaler = [a for a in frais
                          if MAINTENANT - datetime.fromisoformat(a["date"]) <= age_alerte
                          and (mode == "toutes" or a.get("important"))]
            if a_signaler:
                nouveaux_alerte[nom] = a_signaler
        for a in frais:
            vus[a["id"]] = MAINTENANT.isoformat(timespec="seconds")
        log(f"{nom} : {len(recus)} reçus, {len(frais)} nouveaux, {len(garde)} gardés")

    # On oublie les identifiants vus il y a longtemps.
    oubli = MAINTENANT - timedelta(days=jours + 10)
    vus = {k: v for k, v in vus.items() if datetime.fromisoformat(v) >= oubli}

    FICHIER_ARTICLES.parent.mkdir(parents=True, exist_ok=True)
    FICHIER_ETAT.parent.mkdir(parents=True, exist_ok=True)
    FICHIER_ARTICLES.write_text(json.dumps({
        "maj": MAINTENANT.isoformat(timespec="seconds"),
        "entreprises": sortie,
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    FICHIER_ETAT.write_text(json.dumps({
        "vus": vus,
        "entreprises": sorted({e["nom"] for e in sortie} | connues),
        "dernier_passage": MAINTENANT.isoformat(timespec="seconds"),
    }, ensure_ascii=False, indent=0), encoding="utf-8")

    sans_alerte = os.environ.get("VEILLE_SANS_ALERTE") == "1"
    if premiere_fois and not sans_alerte:
        page = url_page()
        texte = (f"✅ Veille activée : {total_nouveaux} articles indexés pour {len(sortie)} entreprises. "
                 "Tu recevras une alerte à chaque nouvelle info importante.")
        envoyer_telegram([html.escape(texte) + (f"\n\n🔎 <a href=\"{page}\">Ouvrir la veille</a>" if page else "")])
        envoyer_ntfy([{"titre": "Veille activée", "message": texte, "tags": ["white_check_mark"]}])
    elif nouveaux_alerte and not sans_alerte:
        blocs, notifs = preparer_alertes(nouveaux_alerte, reglages)
        envoyer_telegram(blocs)
        envoyer_ntfy(notifs)
    log(f"Terminé : {total_nouveaux} nouveaux articles, "
        f"{sum(len(v) for v in nouveaux_alerte.values())} signalés, {erreurs} erreur(s) de récupération.")
    # Échec seulement si aucune source n'a répondu (GitHub t'envoie alors un e-mail).
    return 1 if erreurs and erreurs >= len(entreprises) * len(langues) else 0


if __name__ == "__main__":
    sys.exit(main())
