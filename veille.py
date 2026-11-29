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
USER_AGENT = "Mozilla/5.0 (compatible; veille-boursiere/1.0)"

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
    """Liste de mots -> motif. « mot* » accepte toutes les fins ; « re:... » est une expression régulière."""
    morceaux = []
    for mot in mots or []:
        mot = str(mot).strip()
        if not mot:
            continue
        if mot.startswith("re:"):
            morceaux.append(f"(?:{mot[3:]})")
            continue
        m = sans_accents(mot)
        prefixe = m.endswith("*")
        m = re.sub(r"(\\ | )+", r"\\s+", re.escape(m.rstrip("*"))).replace("'", "['’]")
        debut = r"\b" if re.match(r"\w", m) else ""
        morceaux.append(rf"{debut}{m}\w*" if prefixe else rf"{debut}{m}" + (r"\b" if re.search(r"\w$", m) else ""))
    if not morceaux:
        return None
    return re.compile("(" + "|".join(morceaux) + ")")


def trouve(motif: re.Pattern | None, texte: str) -> str | None:
    if not motif:
        return None
    t = motif.search(sans_accents(texte))
    return t.group(0) if t else None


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


# ───────────────────────── tri ─────────────────────────

class Filtre:
    """Décide si un article est gardé, et s'il est important."""

    def __init__(self, reglages: dict, ent: dict, nom: str):
        doit = ent.get("doit_contenir")
        self.doit = compiler_mots_cles(doit if doit is not None else [nom])
        self.exclure = compiler_mots_cles(list(reglages.get("exclure", [])) + list(ent.get("exclure", [])))
        self.sources = [sans_accents(s) for s in reglages.get("sources_exclues", []) if str(s).strip()]
        self.important = compiler_mots_cles(reglages.get("mots_cles_importants", []))

    def garder(self, a: dict) -> bool:
        source = sans_accents(a.get("source", ""))
        if any(s in source for s in self.sources):
            return False
        if self.doit and not trouve(self.doit, a["titre"]):
            return False
        if self.exclure and trouve(self.exclure, a["titre"]):
            return False
        return True

    def marquer(self, a: dict) -> None:
        mot = trouve(self.important, a["titre"])
        a["important"] = bool(mot)
        if mot:
            a["mot"] = mot
        else:
            a.pop("mot", None)


# ───────────────────────── alertes ─────────────────────────

def url_page() -> str | None:
    depot = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" not in depot:
        return None
    proprio, nom = depot.split("/", 1)
    return f"https://{proprio.lower()}.github.io/{nom}/"


def telegram_pret() -> bool:
    return bool(os.environ.get("TELEGRAM_BOT_TOKEN", "").strip())


def ntfy_pret() -> bool:
    return bool(os.environ.get("NTFY_TOPIC", "").strip())


def envoyer_telegram(blocs: list[str]) -> bool:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token or not blocs:
        return False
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
            log("Telegram : impossible de lire les messages du bot :", type(e).__name__, "(token incorrect ?)")
        if not chat:
            log("Telegram : aucune conversation trouvée. Envoie /start à ton bot, "
                "ou ajoute le secret TELEGRAM_CHAT_ID.")
            return False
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
            # L'erreur complète contiendrait l'adresse avec le token : on ne l'affiche pas.
            log("Telegram : envoi refusé (", type(e).__name__, "). Vérifie TELEGRAM_BOT_TOKEN et TELEGRAM_CHAT_ID.")
            return False
    log(f"Telegram : {len(messages)} message(s) envoyé(s)")
    return True


def envoyer_ntfy(titre: str, message: str, tags: list[str], priorite: int = 3, clic: str | None = None) -> bool:
    sujet = os.environ.get("NTFY_TOPIC", "").strip()
    if not sujet:
        return False
    serveur = os.environ.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
    page = url_page()
    corps = {
        "topic": sujet,
        "title": titre[:250],
        "message": message.encode()[:3800].decode(errors="ignore"),
        "tags": tags,
        "priority": priorite,
    }
    if clic or page:
        corps["click"] = clic or page
    if page:
        corps["actions"] = [{"action": "view", "label": "Ouvrir la veille", "url": page}]
    try:
        telecharger(serveur, data=json.dumps(corps).encode(),
                    entetes={"Content-Type": "application/json"}, essais=2)
    except Exception as e:  # noqa: BLE001
        log("ntfy : envoi échoué :", type(e).__name__)
        return False
    log("ntfy : notification envoyée")
    return True


def heure_paris(iso: str) -> str:
    return datetime.fromisoformat(iso).astimezone(PARIS).strftime("%d/%m %Hh%M")


def alerter(nouveaux: dict[str, list[dict]], reglages: dict) -> None:
    """Une seule alerte par passage, toutes entreprises confondues."""
    maxi = int(reglages.get("alertes_max_par_entreprise", 5))
    page = url_page()
    blocs, lignes_ntfy, total, importants = [], [], 0, 0
    for nom, arts in nouveaux.items():
        arts = sorted(arts, key=lambda a: a["date"], reverse=True)
        montres, reste = arts[:maxi], len(arts) - maxi
        total += len(arts)
        importants += sum(1 for a in arts if a.get("important"))
        lignes = [f"📰 <b>{html.escape(nom)}</b>"]
        for a in montres:
            lignes.append(
                f"• <a href=\"{html.escape(a['lien'], quote=True)}\">{html.escape(a['titre'])}</a>"
                f" <i>({html.escape(a['source'] or '?')}, {heure_paris(a['date'])})</i>")
            lignes_ntfy.append(f"{nom} · {a['titre']} ({a['source'] or '?'})")
        if reste > 0:
            lignes.append(f"<i>… et {reste} autre{'s' if reste > 1 else ''} sur la page</i>")
            lignes_ntfy.append(f"{nom} · … et {reste} autre(s)")
        blocs.append("\n".join(lignes))
    if not total:
        return
    if page:
        blocs[-1] += f"\n\n🔎 <a href=\"{page}\">Toute la veille</a>"
    envoyer_telegram(blocs)
    noms = ", ".join(nouveaux)
    seul = len(lignes_ntfy) == 1 and len(nouveaux) == 1
    envoyer_ntfy(
        f"{total} nouvelle{'s' if total > 1 else ''} info{'s' if total > 1 else ''} · {noms}",
        "\n".join(f"• {l}" for l in lignes_ntfy),
        ["rotating_light"] if importants else ["newspaper"],
        4 if importants else 3,
        next(iter(nouveaux.values()))[0]["lien"] if seul else None,
    )


def bienvenue(canaux: dict, nb_articles: int, nb_entreprises: int) -> None:
    """Message de confirmation la première fois qu'un canal d'alerte est configuré."""
    page = url_page()
    texte = (f"✅ Veille connectée : {nb_articles} articles suivis sur {nb_entreprises} entreprises. "
             "Tu recevras ici une alerte à chaque nouvelle info importante.")
    if telegram_pret() and not canaux.get("telegram"):
        lien = f"\n\n🔎 <a href=\"{page}\">Ouvrir la veille</a>" if page else ""
        if envoyer_telegram([html.escape(texte) + lien]):
            canaux["telegram"] = MAINTENANT.isoformat(timespec="seconds")
    if ntfy_pret() and not canaux.get("ntfy"):
        if envoyer_ntfy("Veille connectée", texte, ["white_check_mark"]):
            canaux["ntfy"] = MAINTENANT.isoformat(timespec="seconds")


# ───────────────────────── enregistrement ─────────────────────────

def charger_json(chemin: Path, defaut):
    try:
        return json.loads(chemin.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return defaut


def ecrire_articles(sortie: list[dict]) -> None:
    """Un article par ligne : fichier compact et historique Git lisible."""
    d = lambda o: json.dumps(o, ensure_ascii=False, separators=(",", ":"))  # noqa: E731
    blocs = []
    for e in sortie:
        tete = {k: v for k, v in e.items() if k != "articles"}
        lignes = ",\n".join(d(a) for a in e["articles"])
        blocs.append(d(tete)[:-1] + ',"articles":[\n' + lignes + "\n]}")
    texte = '{"maj":' + d(MAINTENANT.isoformat(timespec="seconds")) + ',"entreprises":[\n' + ",\n".join(blocs) + "\n]}\n"
    FICHIER_ARTICLES.parent.mkdir(parents=True, exist_ok=True)
    FICHIER_ARTICLES.write_text(texte, encoding="utf-8")


# ───────────────────────── programme principal ─────────────────────────

def main() -> int:
    config = tomllib.loads(FICHIER_CONFIG.read_text(encoding="utf-8"))
    reglages = config.get("reglages", {})
    entreprises = config.get("entreprise", [])
    if not entreprises:
        log("Aucune entreprise dans config.toml")
        return 1
    langues = [l for l in reglages.get("langues", ["fr", "en"]) if l in LOCALES] or ["fr"]
    jours = int(reglages.get("jours_conserves", 21))
    maxi = int(reglages.get("articles_max_par_entreprise", 200))
    age_alerte = timedelta(hours=float(reglages.get("alertes_age_max_heures", 24)))
    limite = MAINTENANT - timedelta(days=jours)

    etat = charger_json(FICHIER_ETAT, {})
    premiere_fois = not etat
    vus: dict[str, str] = etat.get("vus", {})
    connues: set[str] = set(etat.get("entreprises", []))
    canaux: dict = etat.get("canaux", {})

    ancien = charger_json(FICHIER_ARTICLES, {})
    stock: dict[str, list[dict]] = {e["nom"]: e.get("articles", []) for e in ancien.get("entreprises", [])}

    a_signaler: dict[str, list[dict]] = {}
    sortie, erreurs, total_nouveaux = [], 0, 0
    for ent in entreprises:
        nom = str(ent.get("nom", "")).strip()
        if not nom:
            continue
        recherche = str(ent.get("recherche", "")).strip() or f'"{nom}"'
        mode = str(ent.get("alertes", "importantes")).lower()
        filtre = Filtre(reglages, ent, nom)
        recus = []
        for langue in langues:
            try:
                recus += chercher(recherche, langue)
            except Exception as e:  # noqa: BLE001
                erreurs += 1
                log(f"⚠ {nom} [{langue}] : {e}")

        # Les articles déjà stockés repassent dans le filtre : un changement de réglage s'applique tout de suite.
        existants = {}
        for a in stock.get(nom, []):
            if filtre.garder(a):
                filtre.marquer(a)
                existants[a["id"]] = a
        titres_vus = {cle_titre(a["titre"]) for a in existants.values()}
        frais, ecartes = [], 0
        for a in recus:
            a["id"] = identifiant(nom, a["titre"])
            cle = cle_titre(a["titre"])
            if a["id"] in existants or cle in titres_vus:
                continue
            if not filtre.garder(a):
                ecartes += 1
                continue
            titres_vus.add(cle)
            filtre.marquer(a)
            a["vu_le"] = MAINTENANT.isoformat(timespec="seconds")
            existants[a["id"]] = a
            if a["id"] not in vus:
                frais.append(a)
        garde = [a for a in existants.values() if datetime.fromisoformat(a["date"]) >= limite]
        garde.sort(key=lambda a: a["date"], reverse=True)
        garde = garde[:maxi]
        sortie.append({"nom": nom, "cours": ent.get("cours") or None, "alertes": mode, "articles": garde})
        total_nouveaux += len(frais)

        if not premiere_fois and nom in connues and mode != "aucune":
            choisis = [a for a in frais
                       if MAINTENANT - datetime.fromisoformat(a["date"]) <= age_alerte
                       and (mode == "toutes" or a.get("important"))]
            if choisis:
                a_signaler[nom] = choisis
        for a in frais:
            vus[a["id"]] = MAINTENANT.isoformat(timespec="seconds")
        log(f"{nom} : {len(recus)} reçus, {ecartes} écartés par les filtres, {len(frais)} nouveaux, "
            f"{len(garde)} gardés dont {sum(1 for a in garde if a['important'])} importants")

    oubli = MAINTENANT - timedelta(days=jours + 10)
    vus = {k: v for k, v in vus.items() if datetime.fromisoformat(v) >= oubli}

    sans_alerte = os.environ.get("VEILLE_SANS_ALERTE") == "1"
    if not sans_alerte:
        bienvenue(canaux, sum(len(e["articles"]) for e in sortie), len(sortie))
        if a_signaler:
            alerter(a_signaler, reglages)
    if not telegram_pret() and not ntfy_pret():
        log("Aucun canal d'alerte configuré (secrets TELEGRAM_BOT_TOKEN / NTFY_TOPIC vides).")

    ecrire_articles(sortie)
    FICHIER_ETAT.parent.mkdir(parents=True, exist_ok=True)
    FICHIER_ETAT.write_text(json.dumps({
        "vus": vus,
        "entreprises": sorted(e["nom"] for e in sortie),
        "canaux": canaux,
        "dernier_passage": MAINTENANT.isoformat(timespec="seconds"),
    }, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    log(f"Terminé : {total_nouveaux} nouveaux articles, "
        f"{sum(len(v) for v in a_signaler.values())} signalés, {erreurs} erreur(s) de récupération.")
    # Échec seulement si aucune source n'a répondu (GitHub t'envoie alors un e-mail).
    return 1 if erreurs and erreurs >= len(entreprises) * len(langues) else 0


if __name__ == "__main__":
    sys.exit(main())
