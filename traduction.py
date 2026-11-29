"""Traduction anglais → français des titres, hors ligne, avec un modèle libre.

Le modèle vient d'Argos Translate (https://github.com/argosopentech/argos-translate),
un traducteur open source. Il est téléchargé une fois (environ 100 Mo), gardé en cache
par GitHub, puis exécuté avec CTranslate2 : aucun compte, aucune clé, aucun quota.

Dépendances : ctranslate2 et sentencepiece (installées par le workflow).
"""
from __future__ import annotations

import json
import os
import urllib.request
import zipfile
from pathlib import Path

INDEX = "https://raw.githubusercontent.com/argosopentech/argospm-index/main/index.json"
DOSSIER = Path(os.environ.get("VEILLE_MODELES", str(Path.home() / ".cache" / "veille-modeles")))
USER_AGENT = "Mozilla/5.0 (compatible; veille-boursiere/1.0)"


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


class Traducteur:
    def __init__(self, de: str = "en", vers: str = "fr"):
        import ctranslate2  # noqa: PLC0415
        import sentencepiece  # noqa: PLC0415

        modele, source, cible = installer_modele(de, vers)
        self.sp_source = sentencepiece.SentencePieceProcessor(model_file=str(source))
        self.sp_cible = (self.sp_source if cible == source
                         else sentencepiece.SentencePieceProcessor(model_file=str(cible)))
        self.traducteur = ctranslate2.Translator(str(modele), device="cpu",
                                                 intra_threads=os.cpu_count() or 2)

    def traduire(self, textes: list[str]) -> list[str]:
        if not textes:
            return []
        jetons = [self.sp_source.encode(t, out_type=str) for t in textes]
        resultats = self.traducteur.translate_batch(
            jetons, beam_size=4, max_batch_size=32, replace_unknowns=True, max_decoding_length=160)
        sorties = []
        for r in resultats:
            pieces = r.hypotheses[0] if r.hypotheses else []
            sorties.append(self.sp_cible.decode(pieces).strip())
        return sorties
