"""Test temporaire de la traduction (sera supprimé)."""
import json, random, time
import traduction as t

d = json.load(open("docs/articles.json"))
en = [a["titre"] for e in d["entreprises"] for a in e["articles"] if a["langue"] == "en"]
random.seed(7)
echantillon = random.sample(en, 40)
debut = time.time()
res, err = t.TraducteurIA().traduire_partiel(echantillon)
print(f"IA ({t.MODELE_IA}) : {sum(1 for r in res if r)} / {len(res)} en {time.time()-debut:.1f} s ; erreur : {err}")
for src, fr in zip(echantillon, res):
    print("EN :", src)
    print("FR :", fr)
    print("--")
