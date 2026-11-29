"""Traduction anglais → français des titres, hors ligne, avec un modèle libre.

Le modèle vient d'Argos Translate (https://github.com/argosopentech/argos-translate),
un traducteur open source. Il est téléchargé une fois (environ 100 Mo), gardé en cache
par GitHub, puis exécuté avec CTranslate2 : aucun compte, aucune clé, aucun quota.

Les titres anglais sont d'abord préparés (majuscules de titre retirées, noms d'entreprises
protégés, quelques termes boursiers précisés), puis la traduction est nettoyée.

Dépendances : ctranslate2 et sentencepiece (installées par le workflow).
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

INDEX = "https://raw.githubusercontent.com/argosopentech/argospm-index/main/index.json"
DOSSIER = Path(os.environ.get("VEILLE_MODELES", str(Path.home() / ".cache" / "veille-modeles")))
USER_AGENT = "Mozilla/5.0 (compatible; veille-boursiere/1.0)"

# Mots anglais courants : dans un titre « En Majuscules », ils sont remis en minuscules
# pour que le modèle ne les prenne pas pour des noms propres.
COMMUNS = set("""
a an the of to in on for with as at by from into onto over under after before about above below across
against along amid among around behind between beyond despite during except inside near off out outside
past since through throughout toward towards until upon via within without and or but nor so yet if than
then that this these those there here it its itself he him his she her hers they them their theirs we
our ours you your yours me my mine who whom whose which what whatever when where why how all any both
each every few many much more most other another some such no not only own same too very just also still
even again ever never always now once already soon later is are was were be been being am has have had
having do does did doing done will would can could may might must should shall says said say saying sees
see seen saw gets get got makes make made takes take took faces face hits hit rises rise rose falls fall
fell jumps jump surges surge soars soar plunges plunge drops drop slides slide slips slip climbs climb
gains gain loses lose lost cuts cut raises raise raised boosts boost beats beat misses miss tops top
posts post reports report reported warns warn expects expect plans plan launches launch unveils unveil
announces announce buys buy bought sells sell sold acquires acquire wins win won signs sign sues sue sued
probes probe fines fine fined bans ban approves approve rejects reject delays delay pushes push pushed
puts put sets set leads lead led holds hold held keeps keep kept moves move turns turn shows show tells
tell calls call asks ask wants want needs need gives give gave goes go went comes come came looks look
seems seem becomes become remains remain stays stay starts start ends end opens open closes close
returns return backs back hires hire fires fire share shares price prices market markets investor
investors analyst analysts trader traders earnings revenue revenues sales sale profit profits loss losses
growth outlook forecast forecasts guidance quarter quarterly results result year years week weeks day
days month months today tomorrow yesterday billion billions million millions trillion trillions percent
percentage points point deal deals merger acquisition takeover offer bid chief executive founder founders
company companies firm firms group unit business chip chips data center centers centre demand supply
rally rebound rebounds correction crash selloff sell-off fund funds flows outflows inflows holders holder
buyers sellers users customers employees workers staff layoffs jobs job hiring model models software
hardware device devices release update feature features security privacy safety risk risks warning
warnings concern concerns fear fears hope hopes worth value valuation debut listing index level levels
support test tests rate rates hike hikes inflation tariff tariffs trade trades war talks government
lawmakers regulators regulator court judge case lawsuit settlement scandal bribery engineering contract
contracts field gas oil energy power plant plants project projects factory factories plane planes
aircraft order orders delivery deliveries satellite satellites space defense defence manufacturing new
big biggest large largest high higher highest low lower lowest record records best worst latest major
key huge massive strong stronger weak weaker early late long short term half full double global world
national local first last next investment investments history inclusion economic economy financial
finance opportunity opportunities trap bet bets buying selling peak peaks hub maker makers making
plan plans set rival rivals partner partners partnership expansion cash debt bond bonds dividend
dividends buyback buybacks payout shareholders shareholder board vote votes stake stakes talent gods
unique suggests suggest worth stake backing return expected says amid ahead behind sources source
stock stocks await awaits weighs weigh eyes eye targets target nears reaches reach rallies extends
extend jumped soared dropped climbed gained trims trim lifts lift lowers doubles triples outperforms
outperform underperforms underperform slumps slump tumbles tumble sinks sink spikes spike dips dip
recovers recover bounces bounce struggles struggle eases ease extends grows grow shrinks shrink beats
tops misses lags lag reveals reveal confirms confirm denies deny considers consider explores explore
prepares prepare files file seeks seek agrees agree completes complete ends nears expands expand
invests invest backs halts halt pauses pause resumes resume restarts restart could would might next
move moves things thing way ways lot lots
""".split())

# Précisions boursières : remplacements avant traduction (anglais → anglais plus explicite)…
AVANT = [
    (r"\bIPOs?\b", "initial public offering"),
    (r"\bstock markets?\b", "equity market"),
    (r"\bstock exchanges?\b", "exchange"),
    (r"\bstock prices?\b", "share price"),
    (r"\bstocks\b", "shares"),
    (r"\bstock\b", "share price"),
]
# … et corrections après traduction.
APRES = [
    (r"\b(premi[eè]re |)offre publique initiale\b", "introduction en Bourse"),
    (r"\boffre publique de vente initiale\b", "introduction en Bourse"),
    (r"\bintelligence artificielle\b", "IA"),
]

# Jetons de remplacement pour les noms protégés : des mots inventés que le modèle recopie tels quels.
JETONS = ["Zelvaron", "Quorvex", "Brandix", "Talvern", "Morvane", "Kelvor", "Dravix", "Sornel",
          "Velquin", "Tarnex"]


def _telecharger(url: str, vers: Path) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as r, open(vers, "wb") as f:
        while True:
            bloc = r.read(1 << 20)
            if not bloc:
                break
            f.write(bloc)


def _extraire(archive: Path, dossier: Path) -> None:
    with zipfile.ZipFile(archive) as z:
        racine = dossier.resolve()
        for nom in z.namelist():
            cible = (dossier / nom).resolve()
            if racine not in cible.parents and cible != racine:
                raise RuntimeError(f"chemin suspect dans l'archive : {nom}")
        z.extractall(dossier)


def _trouver(dossier: Path) -> tuple[Path, Path, Path] | None:
    """Renvoie (dossier du modèle CTranslate2, sentencepiece source, sentencepiece cible)."""
    modeles = sorted(p.parent for p in dossier.rglob("model.bin"))
    if not modeles:
        return None
    modele = modeles[0]
    source = cible = None
    for p in modele.parent.rglob("*"):
        if p.name in ("sentencepiece.model", "spm.model"):
            source = cible = p
        elif p.name == "source.spm":
            source = p
        elif p.name == "target.spm":
            cible = p
    if not source or not cible:
        return None
    return modele, source, cible


def installer_modele(de: str = "en", vers: str = "fr") -> tuple[Path, Path, Path]:
    deja = _trouver(DOSSIER / f"{de}_{vers}")
    if deja:
        return deja
    DOSSIER.mkdir(parents=True, exist_ok=True)
    liens = [l for l in os.environ.get("VEILLE_MODELE_URL", "").split() if l]
    if not liens:
        req = urllib.request.Request(INDEX, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=30) as r:
            index = json.loads(r.read())
        paquets = [p for p in index if p.get("from_code") == de and p.get("to_code") == vers]
        paquets.sort(key=lambda p: [int(x) for x in str(p.get("package_version", "0")).split(".") if x.isdigit()],
                     reverse=True)
        liens = [l for p in paquets for l in p.get("links", [])]
    erreurs = []
    for lien in liens:
        archive = DOSSIER / f"{de}_{vers}.zip"
        try:
            _telecharger(lien, archive)
            _extraire(archive, DOSSIER / f"{de}_{vers}")
            archive.unlink(missing_ok=True)
            trouve = _trouver(DOSSIER / f"{de}_{vers}")
            if trouve:
                return trouve
            erreurs.append(f"{lien} : modèle introuvable dans l'archive")
        except Exception as e:  # noqa: BLE001
            erreurs.append(f"{lien} : {type(e).__name__} {e}")
    raise RuntimeError("modèle de traduction indisponible (" + " ; ".join(erreurs or ["aucun lien"]) + ")")


# ───────────────────────── préparation et nettoyage ─────────────────────────

def casse_de_phrase(titre: str, proteges: set[str]) -> str:
    """« Bitcoin Price Rebounds As Investors Await » → « Bitcoin price rebounds as investors await »."""
    mots = titre.split(" ")
    alpha = [m for m in mots if re.match(r"[A-Za-z]", m)]
    if len(alpha) < 3 or sum(1 for m in alpha if m[0].isupper()) / len(alpha) < 0.6:
        return titre  # déjà écrit normalement
    sortie = []
    for i, mot in enumerate(mots):
        def baisser(m: re.Match) -> str:
            w = m.group(0)
            if w in proteges or w.isupper() or not w[0].isupper():
                return w
            return w.lower() if w.lower() in COMMUNS else w
        sortie.append(mot if i == 0 else re.sub(r"[A-Za-z]+(?:'[A-Za-z]+)?", baisser, mot))
    return " ".join(sortie)


def proteger(titre: str, proteges: list[str]) -> tuple[str, dict[str, str]]:
    """Remplace les noms protégés par des jetons que le modèle recopie sans les traduire."""
    table, n = {}, 0
    for terme in sorted(proteges, key=len, reverse=True):
        if n >= len(JETONS):
            break
        motif = re.compile(rf"(?<![\w]){re.escape(terme)}(?![\w])", re.IGNORECASE)
        trouves = motif.findall(titre)
        if not trouves:
            continue
        jeton = JETONS[n]
        n += 1
        table[jeton] = trouves[0]
        titre = motif.sub(jeton, titre)
    return titre, table


def nettoyer(texte: str, table: dict[str, str]) -> str:
    texte = texte.replace("▁", " ")
    for jeton, terme in table.items():
        texte = re.sub(rf"{jeton}\w*", terme, texte, flags=re.IGNORECASE)
    for avant, apres in APRES:
        texte = re.sub(avant, apres, texte, flags=re.IGNORECASE)
    texte = re.sub(r"\s+", " ", texte).strip()
    texte = re.sub(r"\s+([,.])", r"\1", texte)
    texte = re.sub(r"(?<=[^\s])([?!;:])(?=\s|$)", r" \1", texte)  # typographie française
    return texte[:1].upper() + texte[1:]


class Traducteur:
    def __init__(self, de: str = "en", vers: str = "fr"):
        import ctranslate2  # noqa: PLC0415
        import sentencepiece  # noqa: PLC0415

        modele, source, cible = installer_modele(de, vers)
        self.sp_source = sentencepiece.SentencePieceProcessor(model_file=str(source))
        self.traducteur = ctranslate2.Translator(str(modele), device="cpu",
                                                 intra_threads=os.cpu_count() or 2)

    def traduire(self, textes: list[str], proteges: list[str] | tuple = ()) -> list[str]:
        if not textes:
            return []
        proteges = [p for p in proteges if p and not p.endswith("*")]
        ens = set(proteges)
        prepares, tables = [], []
        for t in textes:
            t = casse_de_phrase(t, ens)
            for avant, apres in AVANT:
                t = re.sub(avant, apres, t, flags=re.IGNORECASE)
            t, table = proteger(t, proteges)
            prepares.append(t)
            tables.append(table)
        jetons = [self.sp_source.encode(t, out_type=str) for t in prepares]
        resultats = self.traducteur.translate_batch(
            jetons, beam_size=4, max_batch_size=32, replace_unknowns=True, max_decoding_length=160)
        sorties = []
        for r, table in zip(resultats, tables):
            pieces = r.hypotheses[0] if r.hypotheses else []
            sorties.append(nettoyer("".join(pieces), table))
        return sorties


# ───────────────────────── traduction par IA (GitHub Models) ─────────────────────────
# GitHub donne à chaque compte un accès gratuit, avec quotas, à des modèles d'IA.
# Le workflow s'en sert avec son autorisation habituelle (permission « models: read »), sans clé à créer.

URL_IA = "https://models.github.ai/inference/chat/completions"
MODELE_IA = os.environ.get("VEILLE_MODELE_IA", "openai/gpt-4.1-mini")
CONSIGNE_IA = (
    "Tu traduis des titres d'actualité financière de l'anglais vers le français, pour un lecteur francophone. "
    "Règles : style de titre de presse française, concis et naturel ; garde tels quels les noms d'entreprises, "
    "de personnes, de produits, les tickers et les chiffres ; utilise le vocabulaire boursier français "
    "(stock = action, shares = actions, IPO = introduction en Bourse, earnings = résultats, guidance = prévisions, "
    "CEO = PDG, AI = IA) ; n'ajoute ni ne retire aucune information. "
    "Tu reçois un tableau JSON de titres. Réponds uniquement avec un tableau JSON de chaînes : "
    "les traductions, dans le même ordre et en même nombre."
)


class TraducteurIA:
    def __init__(self):
        self.jeton = os.environ.get("GITHUB_TOKEN", "").strip()
        if not self.jeton:
            raise RuntimeError("GITHUB_TOKEN absent")

    def _lot(self, lot: list[str]) -> list[str]:
        corps = {"model": MODELE_IA, "temperature": 0, "messages": [
            {"role": "system", "content": CONSIGNE_IA},
            {"role": "user", "content": json.dumps(lot, ensure_ascii=False)}]}
        req = urllib.request.Request(URL_IA, data=json.dumps(corps).encode(), headers={
            "Authorization": f"Bearer {self.jeton}", "Content-Type": "application/json",
            "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=120) as r:
            brut = r.read()
            statut, type_contenu = r.status, r.headers.get("Content-Type", "")
        try:
            reponse = json.loads(brut)
        except json.JSONDecodeError:
            raise RuntimeError(f"réponse illisible (HTTP {statut}, {type_contenu}, {len(brut)} octets) : "
                               f"{brut[:200]!r}") from None
        texte = reponse["choices"][0]["message"]["content"]
        liste = json.loads(texte[texte.index("["): texte.rindex("]") + 1])
        if not isinstance(liste, list) or len(liste) != len(lot):
            raise RuntimeError(f"{len(liste) if isinstance(liste, list) else '?'} traductions reçues pour {len(lot)} titres")
        return [re.sub(r"\s+", " ", str(x)).strip() for x in liste]

    def traduire_partiel(self, textes: list[str], taille: int = 40) -> tuple[list[str | None], str | None]:
        """Traduit par lots ; s'arrête au premier refus (quota atteint, service indisponible)."""
        sorties: list[str | None] = [None] * len(textes)
        for i in range(0, len(textes), taille):
            try:
                sorties[i:i + taille] = self._lot(textes[i:i + taille])
            except urllib.error.HTTPError as e:
                return sorties, f"HTTP {e.code} {e.read()[:200].decode(errors='ignore')}"
            except Exception as e:  # noqa: BLE001
                return sorties, f"{type(e).__name__} {str(e)[:200]}"
        return sorties, None
