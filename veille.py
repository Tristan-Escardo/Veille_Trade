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
FICHIER_REGLAGES = RACINE / "docs" / "reglages.json"   # modifié par la page Réglages
FICHIER_COURS = RACINE / "docs" / "cours.json"
FICHIER_STATS = RACINE / "docs" / "stats.json"
DOSSIER_GRAPH = RACINE / "docs" / "graph"          # une courbe détaillée par entreprise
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

MOTS_FR = set("le la les des du de un une et est sur pour dans avec au aux par ce cette ces qui que quoi "
              "ses son sa leur leurs plus pas ne sont été être fait face après selon vers chez sans entre "
              "comment pourquoi quand".split())
MOTS_EN = set("the of and to in for on with is are its as at by from this that will after over new says "
              "how why what can could would has have be been was were than into about their your more "
              "stock shares".split())


def detecter_langue(titre: str, defaut: str) -> str:
    """Google Actualités en français contient aussi des titres anglais : on regarde les mots du titre."""
    t = titre.lower()
    mots = re.findall(r"[a-zàâçéèêëîïôûùüÿœ']+", t)
    fr = sum(1 for m in mots if m in MOTS_FR) + 2 * len(re.findall(r"[àâçéèêëîïôûùüœ]", t)) \
        + 2 * len(re.findall(r"\b[ldjnsc][’']", t))
    en = sum(1 for m in mots if m in MOTS_EN) + 2 * len(re.findall(r"[’']s\b", t))
    if fr > en:
        return "fr"
    if en > fr:
        return "en"
    return defaut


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
            "langue": detecter_langue(titre, langue),
        })
    return articles


def chercher(recherche: str, langue: str) -> list[dict]:
    loc = LOCALES[langue]
    q = urllib.parse.quote(f"{recherche} when:2d")
    url = (f"https://news.google.com/rss/search?q={q}"
           f"&hl={loc['hl']}&gl={loc['gl']}&ceid={urllib.parse.quote(loc['ceid'])}")
    return lire_flux(telecharger(url), langue)


# ───────────────────────── sources officielles ─────────────────────────
# Dans config.toml, « officiel » liste les sources de l'entreprise elle-même :
#   "flux URL"         flux RSS ou Atom (salle de presse)
#   "page URL MOTIF"   page de communiqués : chaque nouveau lien contenant MOTIF est une annonce
#   "site DOMAINE"     Google Actualités limité au site officiel

def _texte(el) -> str:
    return re.sub(r"\s+", " ", "".join(el.itertext()) if el is not None else "").strip()


def lire_flux_officiel(xml_bytes: bytes, defaut_source: str) -> list[dict]:
    """Lit un flux RSS ou Atom, quel que soit son espace de noms."""
    racine = ET.fromstring(xml_bytes)
    local = lambda e: e.tag.split("}")[-1]  # noqa: E731
    titre_flux = next((_texte(e) for e in racine if local(e) == "title"), "")
    if not titre_flux:
        canal = next((e for e in racine if local(e) == "channel"), None)
        titre_flux = next((_texte(e) for e in (canal if canal is not None else []) if local(e) == "title"), "")
    source = titre_flux or defaut_source
    articles = []
    for item in (e for e in racine.iter() if local(e) in ("item", "entry")):
        champs = {local(c): c for c in item}
        titre = html.unescape(_texte(champs.get("title")))
        lien_el = champs.get("link")
        lien = ""
        if lien_el is not None:
            lien = (lien_el.get("href") or _texte(lien_el)).strip()
        for c in item:
            if local(c) == "link" and c.get("rel", "alternate") == "alternate" and c.get("href"):
                lien = c.get("href").strip()
                break
        date = MAINTENANT
        for cle in ("pubDate", "published", "updated", "date"):
            if cle in champs and _texte(champs[cle]):
                brut = _texte(champs[cle])
                try:
                    date = parsedate_to_datetime(brut)
                except (TypeError, ValueError):
                    try:
                        date = datetime.fromisoformat(brut.replace("Z", "+00:00"))
                    except ValueError:
                        continue
                if date.tzinfo is None:
                    date = date.replace(tzinfo=timezone.utc)
                break
        if titre and lien.startswith("http"):
            articles.append({"titre": titre, "source": source, "lien": lien,
                             "date": min(date, MAINTENANT).astimezone(timezone.utc).isoformat(timespec="seconds")})
    return articles


def lire_page_officielle(page: bytes, url: str, motif: str) -> dict[str, str]:
    """Liens d'une page de communiqués : {adresse absolue: titre}."""
    liens: dict[str, str] = {}
    for href, interieur in re.findall(r'<a\s[^>]*?href="([^"#]+)"[^>]*>(.*?)</a>', page.decode("utf-8", "ignore"),
                                      flags=re.S | re.I):
        if motif not in href:
            continue
        absolu = urllib.parse.urljoin(url, html.unescape(href))
        texte = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", interieur))).strip()
        if len(texte) < 15:  # « Lire la suite », image… : on reconstruit un titre à partir de l'adresse
            slug = absolu.rstrip("/").rsplit("/", 1)[-1]
            slug = re.sub(r"^\d{4}-\d{2}-", "", slug)
            texte = slug.replace("-", " ").strip().capitalize()
        if len(texte) > len(liens.get(absolu, "")):
            liens[absolu] = texte
    return liens


def recuperer_officiel(ent: dict, langues: list[str], etat: dict) -> tuple[list[dict], set[str]]:
    """Renvoie (articles officiels, sources vues pour la première fois)."""
    nom = str(ent.get("nom", "")).strip()
    articles, nouvelles_sources = [], set()
    connues = etat.setdefault("sources", [])
    pages = etat.setdefault("pages", {})
    for ligne in ent.get("officiel", []) or []:
        morceaux = str(ligne).split()
        if len(morceaux) < 2:
            continue
        genre, cible = morceaux[0].lower(), morceaux[1]
        cle_source = f"{nom}|{genre}|{cible}"
        if cle_source not in connues:
            nouvelles_sources.add(cle_source)
        try:
            if genre == "flux":
                trouves = lire_flux_officiel(telecharger(cible), nom + " (officiel)")
                for a in trouves:
                    a.update(canal="flux", cle_source=cle_source)
            elif genre == "page" and len(morceaux) >= 3:
                liens = lire_page_officielle(telecharger(cible), cible, morceaux[2])
                deja = set(pages.get(cible, []))
                trouves = []
                if cible in pages:  # au premier passage, on mémorise seulement les liens existants
                    for lien, titre in liens.items():
                        if lien not in deja:
                            trouves.append({"titre": titre, "source": nom + " (officiel)", "lien": lien,
                                            "date": MAINTENANT.isoformat(timespec="seconds"),
                                            "canal": "page", "cle_source": cle_source})
                pages[cible] = (list(deja | set(liens)))[-400:]
            elif genre == "site":
                trouves = []
                for langue in langues:
                    for a in chercher(f"site:{cible}", langue):
                        a.update(canal="site", cle_source=cle_source)
                        trouves.append(a)
            else:
                continue
            for a in trouves:
                a["officiel"] = True
                a["langue"] = detecter_langue(a["titre"], a.get("langue") or "en")
            articles += trouves
            if trouves:
                log(f"   {nom} officiel ({genre}) : {len(trouves)} élément(s), ex. « {trouves[0]['titre'][:80]} »")
        except Exception as e:  # noqa: BLE001
            log(f"⚠ {nom} officiel ({genre} {cible}) : {type(e).__name__} {str(e)[:150]}")
    return articles, nouvelles_sources


# ───────────────────────── tri ─────────────────────────

class Filtre:
    """Décide si un article est gardé, et s'il est important."""

    def __init__(self, reglages: dict, ent: dict, nom: str, strict: bool = False):
        self.strict = strict
        doit = ent.get("doit_contenir")
        self.doit = compiler_mots_cles(doit if doit is not None else [nom])
        self.exclure = compiler_mots_cles(list(reglages.get("exclure", [])) + list(ent.get("exclure", [])))
        self.sources = [sans_accents(s) for s in reglages.get("sources_exclues", []) if str(s).strip()]
        self.important = compiler_mots_cles(reglages.get("mots_cles_importants", []))
        self.stricts = compiler_mots_cles(reglages.get("mots_cles_stricts", []))
        self.ignorer_strict = compiler_mots_cles(reglages.get("ignorer_en_mode_strict", []))
        self.officiels = compiler_mots_cles(reglages.get("mots_cles_officiels", []))

    def garder(self, a: dict) -> bool:
        if len(re.sub(r"[\W_]+", "", a["titre"])) < 12 or a["titre"].lstrip().startswith("-"):
            return False  # titre vide ou réduit au nom du site
        source = sans_accents(a.get("source", ""))
        if any(s in source for s in self.sources):
            return False
        communique = a.get("canal") in ("flux", "page")  # annonce de l'entreprise : pas besoin de citer son nom
        if self.doit and not communique and not trouve(self.doit, a["titre"]):
            return False
        if self.exclure and trouve(self.exclure, a["titre"]):
            return False
        return True

    def marquer(self, a: dict) -> None:
        """imp_n : important selon les critères normaux ; imp_s : selon les critères stricts.
        « important » est celui des deux qui s'applique à cette entreprise."""
        mot_n = trouve(self.important, a["titre"])
        mot_s = None if trouve(self.ignorer_strict, a["titre"]) else trouve(self.stricts, a["titre"])
        if a.get("canal") in ("flux", "page"):  # communiqué officiel : sujets d'entreprise en plus
            mot_o = trouve(self.officiels, a["titre"])
            mot_n, mot_s = mot_n or mot_o, mot_s or mot_o
        for cle, val in (("imp_n", mot_n), ("imp_s", mot_s)):
            if val:
                a[cle] = True
            else:
                a.pop(cle, None)
        mot = mot_s if self.strict else mot_n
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
    trouve_seul = False
    if not chat:
        try:
            maj = json.loads(telecharger(f"{base}/getUpdates"))
            for u in reversed(maj.get("result", [])):
                c = (u.get("message") or {}).get("chat") or {}
                if c.get("type") == "private":
                    chat = str(c["id"])
                    trouve_seul = True
                    break
        except Exception as e:  # noqa: BLE001
            log("Telegram : impossible de lire les messages du bot :", type(e).__name__, "(token incorrect ?)")
        if not chat:
            log("Telegram : aucune conversation trouvée. Envoie /start à ton bot, "
                "ou ajoute le secret TELEGRAM_CHAT_ID.")
            return False
    if trouve_seul:
        # Telegram n'en garde la trace que 24 h : on donne le numéro à enregistrer comme secret.
        depot = os.environ.get("GITHUB_REPOSITORY", "")
        lien = f"https://github.com/{depot}/settings/secrets/actions/new" if depot else ""
        blocs = blocs[:-1] + [blocs[-1] + (
            "\n\nℹ️ Dernière étape : ajoute dans GitHub le secret <b>TELEGRAM_CHAT_ID</b> "
            f"avec la valeur <code>{html.escape(chat)}</code>, sinon les alertes Telegram s'arrêteront d'ici 24 h."
            + (f"\n<a href=\"{lien}\">Ajouter le secret</a>" if lien else ""))]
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


def titre_affiche(a: dict, traduit: bool) -> tuple[str, bool]:
    if traduit and a.get("titre_fr"):
        return a["titre_fr"], True
    return a["titre"], False


def alerter(nouveaux: dict[str, list[dict]], reglages: dict, resume: str | None = None,
            traduit: bool = True) -> None:
    """Une seule alerte par passage (ou par résumé), toutes entreprises confondues."""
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
            titre, est_trad = titre_affiche(a, traduit)
            mention = (", trad. auto" if est_trad else "") + (", 📢 officiel" if a.get("officiel") else "")
            lignes.append(
                f"• <a href=\"{html.escape(a['lien'], quote=True)}\">{html.escape(titre)}</a>"
                f" <i>({html.escape(a['source'] or '?')}, {heure_paris(a['date'])}{mention})</i>")
            if est_trad:
                lignes.append(f"   <i>🇬🇧 {html.escape(a['titre'])}</i>")
            elif a.get("langue") == "en":
                titre = "🇬🇧 " + titre
            lignes_ntfy.append(f"{nom} · {titre} ({a['source'] or '?'}{mention})"
                               + (f"\n   🇬🇧 {a['titre']}" if est_trad else ""))
        if reste > 0:
            lignes.append(f"<i>… et {reste} autre{'s' if reste > 1 else ''} sur la page</i>")
            lignes_ntfy.append(f"{nom} · … et {reste} autre(s)")
        blocs.append("\n".join(lignes))
    if not total:
        return
    if page:
        blocs[-1] += f"\n\n🔎 <a href=\"{page}\">Toute la veille</a>"
    infos = f"{total} info{'s' if total > 1 else ''}"
    if resume:
        blocs.insert(0, f"🗞️ <b>{html.escape(resume)}</b> · {infos}")
    envoyer_telegram(blocs)
    noms = ", ".join(nouveaux)
    seul = len(lignes_ntfy) == 1 and len(nouveaux) == 1 and not resume
    envoyer_ntfy(
        f"{resume} · {infos}" if resume else
        f"{total} nouvelle{'s' if total > 1 else ''} info{'s' if total > 1 else ''} · {noms}",
        "\n".join(f"• {l}" for l in lignes_ntfy),
        ["rotating_light"] if importants else ["newspaper"],
        4 if importants else 3,
        next(iter(nouveaux.values()))[0]["lien"] if seul else None,
    )


REGLAGES_DEFAUT = {"version": 1, "muet_jusqua": None, "mode": "immediat",
                   "heures_resume": [8, 13, 18, 22], "strict": {}, "langue": "traduit"}


def charger_reglages_app() -> dict:
    """Réglages choisis sur la page web (docs/reglages.json), vérifiés et complétés."""
    brut = charger_json(FICHIER_REGLAGES, {})
    r = dict(REGLAGES_DEFAUT)
    if isinstance(brut, dict):
        if brut.get("mode") in ("immediat", "resume"):
            r["mode"] = brut["mode"]
        if brut.get("langue") in ("traduit", "fr", "tout"):
            r["langue"] = brut["langue"]
        heures = brut.get("heures_resume")
        if isinstance(heures, list):
            h = sorted({int(x) for x in heures if isinstance(x, (int, float)) and 0 <= int(x) <= 23})
            r["heures_resume"] = h or REGLAGES_DEFAUT["heures_resume"]
        if isinstance(brut.get("strict"), dict):
            r["strict"] = {str(k): bool(v) for k, v in brut["strict"].items()}
        m = brut.get("muet_jusqua")
        if m == "toujours":
            r["muet_jusqua"] = m
        elif isinstance(m, str):
            try:
                d = datetime.fromisoformat(m.replace("Z", "+00:00"))
                r["muet_jusqua"] = (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).isoformat()
            except ValueError:
                pass
    return r


def est_muet(app: dict) -> bool:
    m = app.get("muet_jusqua")
    return m == "toujours" or (isinstance(m, str) and datetime.fromisoformat(m) > MAINTENANT)


def dernier_creneau(heures: list[int]) -> datetime:
    """Dernière heure de résumé déjà passée (heure de Paris)."""
    ici = MAINTENANT.astimezone(PARIS)
    for jours in (0, 1):
        jour = (ici - timedelta(days=jours)).date()
        for h in sorted(heures, reverse=True):
            creneau = datetime(jour.year, jour.month, jour.day, h, tzinfo=PARIS)
            if creneau <= ici:
                return creneau
    return ici


MOTS_VIDES = set("""
avec pour dans sans selon apres avant contre entre leur leurs plus moins tout tous toute toutes cette celui
celle ceux elles sont etre fait faire font peut doit veut aussi encore deja meme comme quand alors ainsi chez
vers sous this that with from will what when where which their there have been into over after about says
said could would should more most than then they them your just also amid ahead action actions bourse stock
stocks shares share prix price cours marche market news nouvelle nouvelles infos annonce announces
""".split())


def cles_info(titre: str, exclus: set[str]) -> set[str]:
    """Mots porteurs de sens d'un titre (sans le nom de l'entreprise), pour repérer une même info."""
    cles = set()
    for m in re.findall(r"[a-z0-9]+", sans_accents(titre)):
        if m.isdigit():
            if len(m) >= 2 and set(m) != {"0"} and not (len(m) == 4 and 2015 <= int(m) <= 2035):
                cles.add(m)
        elif len(m) >= 4 and m not in MOTS_VIDES and m not in exclus:
            cles.add(m[:-1] if len(m) > 4 and m.endswith("s") else m)
    return cles


def meme_info(a: set[str], b: set[str]) -> bool:
    commun = len(a & b)
    return commun >= 2 and commun / max(1, min(len(a), len(b))) >= 0.5


def retirer_doublons(candidats: dict[str, list[dict]], etat: dict, exclus: dict[str, set[str]]) -> dict[str, list[dict]]:
    """Garde la première version d'une info ; ignore ses reprises (autres journaux, autre langue) sur 24 h."""
    limite = (MAINTENANT - timedelta(hours=24)).isoformat()
    recentes = [r for r in etat.get("alertes_recentes", []) if r.get("t", "") >= limite]
    gardes, ecartes = {}, 0
    for nom, arts in candidats.items():
        # À vitesse égale (même passage), la version française passe en premier.
        for a in sorted(arts, key=lambda x: (x.get("langue") != "fr", x["date"])):
            cles = cles_info(a.get("titre_fr") or a["titre"], exclus.get(nom, set()))
            if any(r["nom"] == nom and meme_info(cles, set(r["cles"])) for r in recentes):
                ecartes += 1
                continue
            recentes.append({"t": MAINTENANT.isoformat(timespec="seconds"), "nom": nom, "cles": sorted(cles)})
            gardes.setdefault(nom, []).append(a)
    if ecartes:
        log(f"Doublons : {ecartes} reprise(s) d'une info déjà signalée, non envoyée(s).")
    etat["alertes_recentes"] = recentes[-400:]
    return gardes


def distribuer(candidats: dict[str, list[dict]], etat: dict, reglages: dict, app: dict,
               exclus: dict[str, set[str]] | None = None) -> None:
    """Envoie, met en attente ou ignore les alertes selon les réglages de la page."""
    attente: dict[str, list[dict]] = etat.setdefault("en_attente", {})
    nb = sum(len(v) for v in candidats.values())
    if est_muet(app):
        if nb:
            log(f"Alertes en pause : {nb} info(s) non envoyée(s), visibles sur la page.")
        attente.clear()
        etat["dernier_resume"] = dernier_creneau(app["heures_resume"]).isoformat()
        return
    candidats = retirer_doublons(candidats, etat, exclus or {})
    nb = sum(len(v) for v in candidats.values())
    if app["mode"] == "immediat":
        # S'il reste des infos d'un ancien mode résumé, elles partent avec les nouvelles.
        for nom, arts in attente.items():
            deja = {a["id"] for a in candidats.get(nom, [])}
            candidats.setdefault(nom, []).extend(a for a in arts if a["id"] not in deja)
        attente.clear()
        if any(candidats.values()):
            alerter({k: v for k, v in candidats.items() if v}, reglages, traduit=app["langue"] == "traduit")
        return
    # Mode résumé : on met de côté, puis on envoie tout à l'heure prévue.
    for nom, arts in candidats.items():
        file = attente.setdefault(nom, [])
        deja = {a["id"] for a in file}
        file.extend({k: a[k] for k in ("id", "titre", "titre_fr", "langue", "source", "lien", "date", "important",
                                       "officiel") if k in a}
                    for a in arts if a["id"] not in deja)
        del file[:-40]
    creneau = dernier_creneau(app["heures_resume"])
    dernier = etat.get("dernier_resume")
    if not dernier:
        etat["dernier_resume"] = creneau.isoformat()
        log(f"Mode résumé activé : {nb} info(s) mise(s) de côté pour le prochain résumé.")
        return
    if creneau <= datetime.fromisoformat(dernier):
        if nb:
            log(f"Mode résumé : {nb} info(s) mise(s) de côté pour le prochain résumé.")
        return
    etat["dernier_resume"] = creneau.isoformat()
    limite = MAINTENANT - timedelta(hours=36)
    a_envoyer = {nom: [a for a in arts if datetime.fromisoformat(a["date"]) >= limite]
                 for nom, arts in attente.items()}
    a_envoyer = {k: v for k, v in a_envoyer.items() if v}
    attente.clear()
    if a_envoyer:
        alerter(a_envoyer, reglages, resume=f"Résumé de {creneau.hour} h", traduit=app["langue"] == "traduit")
    else:
        log(f"Résumé de {creneau.hour} h : rien d'important depuis le précédent.")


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


# ───────────────────────── traduction ─────────────────────────

VERSION_TRADUCTION = 2  # à augmenter pour refaire toutes les traductions


def traduire_titres(sortie: list[dict], proteges: list[str], maxi: int = 800) -> None:
    """Ajoute « titre_fr » aux articles anglais pas encore traduits (les plus récents d'abord)."""
    a_faire = [a for e in sortie for a in e["articles"]
               if a.get("langue") == "en" and a.get("trad") != VERSION_TRADUCTION]
    if not a_faire:
        return
    a_faire.sort(key=lambda a: a["date"], reverse=True)
    a_faire = a_faire[:maxi]
    debut = time.time()
    try:
        from traduction import Traducteur  # noqa: PLC0415
        traductions = Traducteur().traduire([a["titre"] for a in a_faire], proteges)
    except Exception as e:  # noqa: BLE001
        log(f"Traduction indisponible pour ce passage, titres gardés en anglais : {type(e).__name__} {str(e)[:300]}")
        return
    n = 0
    for a, t in zip(a_faire, traductions):
        a["trad"] = VERSION_TRADUCTION
        if t and t.strip() and t.strip() != a["titre"]:
            a["titre_fr"] = t.strip()
            n += 1
        else:
            a.pop("titre_fr", None)
    log(f"Traduction : {n} titres traduits en {time.time() - debut:.0f} s.")
    for a in a_faire[:3]:
        log(f"   « {a['titre']} » → « {a.get('titre_fr', '?')} »")


# ───────────────────────── cours de bourse ─────────────────────────
# Source : l'API de graphiques de Yahoo Finance (gratuite, sans clé, non officielle).
# Cours différés de quelques minutes ; si la source ne répond pas, la page n'affiche simplement pas de cours.

def _nom_correspond(ent: dict, nom_officiel: str) -> bool:
    """Vérifie que le symbole désigne bien l'entreprise (évite d'afficher le cours d'une autre)."""
    officiel = sans_accents(nom_officiel)
    termes = [str(ent.get("nom", ""))] + [str(t).rstrip("*") for t in ent.get("doit_contenir", [])]
    return any(len(t) >= 3 and sans_accents(t) in officiel for t in termes)


def _reduire(points: list, maxi: int = 60) -> list:
    if len(points) <= maxi:
        return points
    pas = len(points) / maxi
    return [points[int(i * pas)] for i in range(maxi - 1)] + [points[-1]]


def _slug(nom: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", sans_accents(nom)).strip("-") or "x"


def _arrondi(c) -> float:
    c = float(c)
    return round(c, 2 if abs(c) >= 100 else 4)


def _seance(meta: dict, serie: list, crypto: bool) -> list[int] | None:
    """Début et fin de la dernière séance (celle du dernier point), en secondes Unix.
    Crypto : marché continu, la « séance » est les 24 dernières heures."""
    if not serie:
        return None
    dernier = int(serie[-1][0])
    if crypto:
        return [dernier - 86400, dernier]
    periodes = meta.get("tradingPeriods")
    if isinstance(periodes, dict):
        periodes = periodes.get("regular")
    candidats = []
    for jour in periodes or []:
        for p in (jour if isinstance(jour, list) else [jour]):
            if isinstance(p, dict) and "start" in p and "end" in p:
                candidats.append((int(p["start"]), int(p["end"])))
    for debut, fin in sorted(candidats, reverse=True):
        if debut <= dernier <= fin + 600:
            return [debut, fin]
    decalage = int(meta.get("gmtoffset") or 0)  # repli : le même jour calendaire, à l'heure de la place
    jour = (dernier + decalage) // 86400
    return [min(int(t) for t, _ in serie if (int(t) + decalage) // 86400 == jour), dernier]


def _ecrire_graph(chemin: Path, tete: dict, series: dict) -> None:
    """Un point par ligne : l'historique Git ne garde que les lignes ajoutées."""
    d = lambda o: json.dumps(o, ensure_ascii=False, separators=(",", ":"))  # noqa: E731
    lignes = ["{" + d(tete)[1:-1] + ","]
    for i, (cle, pts) in enumerate(series.items()):
        lignes.append(f'"{cle}":[')
        lignes.append(",\n".join(d(p) for p in pts))
        lignes.append("]" + ("," if i < len(series) - 1 else ""))
    lignes.append("}")
    chemin.write_text("\n".join(lignes) + "\n", encoding="utf-8")


def enregistrer_graph(nom: str, symbole: str, meta: dict, serie: list, reference, crypto: bool) -> str:
    """Courbe d'une entreprise pour la page : points toutes les 5 minutes sur 5 jours,
    et clôtures quotidiennes sur 5 ans (rafraîchies deux fois par jour)."""
    DOSSIER_GRAPH.mkdir(parents=True, exist_ok=True)
    chemin = DOSSIER_GRAPH / f"{_slug(nom)}.json"
    ancien = charger_json(chemin, {})
    jours, jours_maj = ancien.get("jours") or [], ancien.get("jours_maj")
    try:
        a_jour = jours and jours_maj and datetime.fromisoformat(jours_maj) > MAINTENANT - timedelta(hours=12)
    except ValueError:
        a_jour = False
    if not a_jour:
        try:
            url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbole)}"
                   "?range=5y&interval=1d")
            res = json.loads(telecharger(url, essais=2))["chart"]["result"][0]
            cl = (res.get("indicators", {}).get("quote") or [{}])[0].get("close") or []
            nouveaux = [[int(t), _arrondi(c)] for t, c in zip(res.get("timestamp") or [], cl) if c is not None]
            if nouveaux:
                jours, jours_maj = nouveaux, MAINTENANT.isoformat(timespec="seconds")
        except Exception as e:  # noqa: BLE001
            log(f"Historique {nom} indisponible : {type(e).__name__} {str(e)[:120]}")
    tete = {
        "nom": nom, "symbole": symbole, "devise": meta.get("currency") or "", "crypto": crypto,
        "maj": MAINTENANT.isoformat(timespec="seconds"),
        "heure": int(meta.get("regularMarketTime") or 0),
        "prix": _arrondi(meta["regularMarketPrice"]),
        "prec": _arrondi(reference) if reference else None,
        "seance": _seance(meta, serie, crypto),
        "fuseau": meta.get("exchangeTimezoneName") or "",
        "jours_maj": jours_maj,
    }
    _ecrire_graph(chemin, tete, {"pts": [[int(t), _arrondi(c)] for t, c in serie], "jours": jours})
    return f"graph/{chemin.name}"


def diagnostic_cors() -> None:
    """Temporaire : ces sources acceptent-elles d'être appelées directement par une page web ?"""
    ua = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
          "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")
    for url in ("https://query1.finance.yahoo.com/v8/finance/chart/AAPL?range=1d&interval=1m",
                "https://query2.finance.yahoo.com/v8/finance/chart/TTE.PA?range=1d&interval=1m",
                "https://data-api.binance.vision/api/v3/klines?symbol=BTCEUR&interval=1m&limit=2",
                "https://api.binance.com/api/v3/klines?symbol=BTCEUR&interval=1m&limit=2",
                "https://api.exchange.coinbase.com/products/BTC-EUR/candles?granularity=60",
                "https://api.kraken.com/0/public/OHLC?pair=XBTEUR&interval=1"):
        hote = urllib.parse.urlsplit(url).netloc
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua, "Origin": "https://exemple.github.io"})
            with urllib.request.urlopen(req, timeout=15) as r:
                code, h = r.status, r.headers
        except urllib.error.HTTPError as e:
            code, h = e.code, e.headers
        except Exception as e:  # noqa: BLE001
            log(f"CORS {hote} : {type(e).__name__} {str(e)[:80]}")
            continue
        log(f"CORS {hote} : HTTP {code}, allow-origin={h.get('Access-Control-Allow-Origin')!r}, "
            f"credentials={h.get('Access-Control-Allow-Credentials')!r}")


def recuperer_cours(entreprises: list[dict]) -> dict:
    cours = {}
    for ent in entreprises:
        nom, symbole = str(ent.get("nom", "")).strip(), str(ent.get("symbole", "")).strip()
        if not nom or not symbole:
            continue
        url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbole)}"
               "?range=5d&interval=5m&includePrePost=false")
        try:
            donnees = json.loads(telecharger(url, essais=2))
            res = donnees["chart"]["result"][0]
            meta = res["meta"]
            officiel = meta.get("longName") or meta.get("shortName") or ""
            if not _nom_correspond(ent, officiel):
                log(f"Cours {nom} : le symbole {symbole} correspond à « {officiel or '?'} », ignoré.")
                continue
            prix = float(meta["regularMarketPrice"])
            heures = res.get("timestamp") or []
            clotures = (res.get("indicators", {}).get("quote") or [{}])[0].get("close") or []
            serie = [(t, c) for t, c in zip(heures, clotures) if c is not None]
            crypto = str(meta.get("instrumentType", "")).upper() == "CRYPTOCURRENCY"
            decalage = int(meta.get("gmtoffset") or 0)
            reference = None
            if crypto:  # marché ouvert en continu : variation sur 24 h
                avant = [c for t, c in serie if t <= int(meta.get("regularMarketTime", 0)) - 86400]
                reference = avant[-1] if avant else None
            else:  # variation depuis la clôture de la séance précédente
                jour = (int(meta.get("regularMarketTime", 0)) + decalage) // 86400
                avant = [c for t, c in serie if (t + decalage) // 86400 < jour]
                reference = avant[-1] if avant else meta.get("chartPreviousClose")
            cours[nom] = {
                "symbole": symbole,
                "nom_officiel": officiel,
                "prix": round(prix, 4),
                "devise": meta.get("currency") or "",
                "variation": round((prix / float(reference) - 1) * 100, 2) if reference else None,
                "periode": "24 h" if crypto else "séance",
                "heure": datetime.fromtimestamp(int(meta.get("regularMarketTime", 0)), timezone.utc)
                .isoformat(timespec="seconds"),
                "historique": [round(float(c), 4) for c in _reduire([c for _, c in serie])],
            }
            try:
                cours[nom]["graph"] = enregistrer_graph(nom, symbole, meta, serie, reference, crypto)
            except Exception as e:  # noqa: BLE001
                log(f"Courbe {nom} non enregistrée : {type(e).__name__} {str(e)[:120]}")
        except Exception as e:  # noqa: BLE001
            log(f"Cours {nom} ({symbole}) indisponible : {type(e).__name__} {str(e)[:120]}")
    if DOSSIER_GRAPH.is_dir():  # courbes d'entreprises qui ne sont plus suivies
        gardes = {f"{_slug(str(e.get('nom', '')).strip())}.json" for e in entreprises}
        for f in DOSSIER_GRAPH.glob("*.json"):
            if f.name not in gardes:
                f.unlink()
    if cours:
        log(f"Cours : {len(cours)} récupérés ({', '.join(f'{n} {c['prix']:g} {c['devise']}' for n, c in cours.items())}).")
    return cours


def mettre_a_jour_stats(nouveaux_par_ent: dict[str, int]) -> None:
    """Nombre d'articles nouveaux par entreprise et par jour (heure de Paris), sur 30 jours."""
    stats = charger_json(FICHIER_STATS, {})
    jour = MAINTENANT.astimezone(PARIS).date().isoformat()
    limite = (MAINTENANT.astimezone(PARIS).date() - timedelta(days=30)).isoformat()
    for nom, n in nouveaux_par_ent.items():
        jours = {j: v for j, v in stats.get(nom, {}).items() if j >= limite}
        jours[jour] = jours.get(jour, 0) + n
        stats[nom] = jours
    stats = {k: v for k, v in stats.items() if k in nouveaux_par_ent}
    FICHIER_STATS.write_text(json.dumps(stats, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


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
    app = charger_reglages_app()
    if app["langue"] == "fr":
        langues = ["fr"]
    premiere_fois = not etat
    vus: dict[str, str] = etat.get("vus", {})
    connues: set[str] = set(etat.get("entreprises", []))
    canaux: dict = etat.get("canaux", {})

    ancien = charger_json(FICHIER_ARTICLES, {})
    stock: dict[str, list[dict]] = {e["nom"]: e.get("articles", []) for e in ancien.get("entreprises", [])}

    a_signaler: dict[str, list[dict]] = {}
    nouveaux_par_ent: dict[str, int] = {}
    sortie, erreurs, total_nouveaux = [], 0, 0
    for ent in entreprises:
        nom = str(ent.get("nom", "")).strip()
        if not nom:
            continue
        recherche = str(ent.get("recherche", "")).strip() or f'"{nom}"'
        mode = str(ent.get("alertes", "importantes")).lower()
        strict = bool(app["strict"].get(nom, False))
        filtre = Filtre(reglages, ent, nom, strict)
        recus = []
        for langue in langues:
            try:
                recus += chercher(recherche, langue)
            except Exception as e:  # noqa: BLE001
                erreurs += 1
                log(f"⚠ {nom} [{langue}] : {e}")
        officiels, sources_neuves = recuperer_officiel(ent, langues, etat)
        recus = officiels + recus  # à titre égal, la version officielle est gardée

        # Les articles déjà stockés repassent dans le filtre : un changement de réglage s'applique tout de suite.
        existants = {}
        for a in stock.get(nom, []):
            a["langue"] = detecter_langue(a["titre"], a.get("langue", "fr"))
            if a.get("langue") in langues and filtre.garder(a):
                filtre.marquer(a)
                existants[a["id"]] = a
        titres_vus = {cle_titre(a["titre"]) for a in existants.values()}
        frais, ecartes = [], 0
        for a in recus:
            if a["langue"] not in langues:
                continue  # titre anglais trouvé dans Google Actualités en français
            if len(re.sub(r"[\W_]+", "", a["titre"])) < 12 or a["titre"].lstrip().startswith("-"):
                continue  # titre vide ou réduit au nom du site
            a["id"] = identifiant(nom, a["titre"])
            cle = cle_titre(a["titre"])
            if a["id"] in existants or cle in titres_vus:
                if a.get("officiel") and a["id"] in existants:
                    existants[a["id"]]["officiel"] = True  # déjà vu ailleurs : on le marque officiel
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
        recents = sorted((a for a in existants.values() if datetime.fromisoformat(a["date"]) >= limite),
                         key=lambda a: a["date"], reverse=True)
        officiels_gardes = [a for a in recents if a.get("officiel")][:40]
        presse = [a for a in recents if not a.get("officiel")][:maxi]
        garde = sorted(officiels_gardes + presse, key=lambda a: a["date"], reverse=True)
        sortie.append({"nom": nom, "cours": ent.get("cours") or None, "alertes": mode,
                       "strict": strict, "articles": garde})
        total_nouveaux += len(frais)
        nouveaux_par_ent[nom] = len(frais)

        if not premiere_fois and nom in connues and mode != "aucune":
            choisis = [a for a in frais
                       if MAINTENANT - datetime.fromisoformat(a["date"]) <= age_alerte
                       and a.get("cle_source") not in sources_neuves
                       and (mode == "toutes" or a.get("important"))]
            if choisis:
                a_signaler[nom] = choisis
        for a in frais:
            vus[a["id"]] = MAINTENANT.isoformat(timespec="seconds")
            a.pop("cle_source", None)
        etat["sources"] = sorted(set(etat.get("sources", [])) | sources_neuves)
        log(f"{nom} : {len(recus)} reçus, {ecartes} écartés par les filtres, {len(frais)} nouveaux, "
            f"{len(garde)} gardés dont {sum(1 for a in garde if a['important'])} importants")

    if app["langue"] == "traduit":
        proteges = [p for ent in entreprises for p in [str(ent.get("nom", ""))] + list(ent.get("doit_contenir", []))]
        traduire_titres(sortie, proteges)

    oubli = MAINTENANT - timedelta(days=jours + 10)
    vus = {k: v for k, v in vus.items() if datetime.fromisoformat(v) >= oubli}

    sans_alerte = os.environ.get("VEILLE_SANS_ALERTE") == "1"
    if not sans_alerte:
        bienvenue(canaux, sum(len(e["articles"]) for e in sortie), len(sortie))
        exclus = {}
        for ent in entreprises:
            termes = [str(ent.get("nom", ""))] + [str(t).rstrip("*") for t in ent.get("doit_contenir", [])]
            exclus[str(ent.get("nom", "")).strip()] = {m for t in termes for m in re.findall(r"[a-z0-9]+", sans_accents(t))}
        distribuer(a_signaler, etat, reglages, app, exclus)
    if not telegram_pret() and not ntfy_pret():
        log("Aucun canal d'alerte configuré (secrets TELEGRAM_BOT_TOKEN / NTFY_TOPIC vides).")

    ecrire_articles(sortie)
    if not premiere_fois:
        mettre_a_jour_stats(nouveaux_par_ent)
    cours = recuperer_cours(entreprises)
    diagnostic_cors()
    if cours:
        FICHIER_COURS.write_text(json.dumps({"maj": MAINTENANT.isoformat(timespec="seconds"), "cours": cours},
                                            ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    FICHIER_ETAT.parent.mkdir(parents=True, exist_ok=True)
    FICHIER_ETAT.write_text(json.dumps({
        "vus": vus,
        "entreprises": sorted(e["nom"] for e in sortie),
        "canaux": canaux,
        "en_attente": etat.get("en_attente", {}),
        "dernier_resume": etat.get("dernier_resume"),
        "alertes_recentes": etat.get("alertes_recentes", []),
        "sources": etat.get("sources", []),
        "pages": etat.get("pages", {}),
        "dernier_passage": MAINTENANT.isoformat(timespec="seconds"),
    }, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    log(f"Terminé : {total_nouveaux} nouveaux articles, "
        f"{sum(len(v) for v in a_signaler.values())} à signaler, {erreurs} erreur(s) de récupération. "
        f"Réglages : {'pause' if est_muet(app) else app['mode']}, langue {app['langue']}"
        f"{', strict : ' + ', '.join(k for k, v in app['strict'].items() if v) if any(app['strict'].values()) else ''}.")
    # Échec seulement si aucune source n'a répondu (GitHub t'envoie alors un e-mail).
    return 1 if erreurs and erreurs >= len(entreprises) * len(langues) else 0


if __name__ == "__main__":
    sys.exit(main())
