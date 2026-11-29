"""Test temporaire de la traduction (sera supprimé)."""
import json, random, time
import traduction as t

d = json.load(open("docs/articles.json"))
en = [a["titre"] for e in d["entreprises"] for a in e["articles"] if a["langue"] == "en"]
random.seed(7)
echantillon = random.sample(en, 40)
for url in ["https://models.github.ai/inference/chat/completions",
            "https://models.inference.ai.azure.com/chat/completions"]:
    for modele in ["openai/gpt-4.1-mini", "gpt-4o-mini"]:
        t.URL_IA, t.MODELE_IA = url, modele
        debut = time.time()
        res, err = t.TraducteurIA().traduire_partiel(echantillon[:3])
        print(f"{url} | {modele} : {sum(1 for r in res if r)}/3 en {time.time()-debut:.1f} s ; erreur : {err}")
        if not err:
            res, err = t.TraducteurIA().traduire_partiel(echantillon)
            print(f"=> 40 titres : {sum(1 for r in res if r)}/40 ; erreur : {err}")
            for src, fr in zip(echantillon, res):
                print("EN :", src)
                print("FR :", fr)
            raise SystemExit
