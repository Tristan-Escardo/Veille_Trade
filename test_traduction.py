"""Test temporaire de la traduction (sera supprimé)."""
import json, random, re, time, tomllib
import traduction as t

config = tomllib.load(open("config.toml", "rb"))
proteges = []
for e in config["entreprise"]:
    proteges += [e["nom"]] + [m for m in e.get("doit_contenir", []) if not m.endswith("*")]
d = json.load(open("docs/articles.json"))
en = [a["titre"] for e in d["entreprises"] for a in e["articles"] if a["langue"] == "en"]
random.seed(7)
echantillon = random.sample(en, 40)
tr = t.Traducteur()
debut = time.time()
nouveaux = tr.traduire(echantillon, proteges)
print(f"{len(echantillon)} titres en {time.time()-debut:.1f} s")
for src, fr in zip(echantillon, nouveaux):
    print("EN :", src)
    print("FR :", fr)
    print("--")
