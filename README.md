# Veille boursière

Toutes les 10 minutes, GitHub récupère les derniers articles de Google Actualités (français et anglais, l'anglais traduit automatiquement) sur les entreprises de `config.toml`. Il filtre le bruit, met à jour la page web et envoie **une alerte groupée** (Telegram et ntfy) quand une info importante tombe.

**Page web : https://tristan-escardo.github.io/Veille_Trade/**

Tout tourne sur GitHub, gratuitement, même quand ton ordinateur est éteint.

## Page Réglages

Bouton **Réglages** en haut de la page web (adresse directe : https://tristan-escardo.github.io/Veille_Trade/#reglages) :

- **Pause des alertes** : 1 h, jusqu'à demain 8 h, 24 h ou illimitée. Rien n'est envoyé pendant une pause ; tout reste visible sur la page.
- **Rythme** : alertes au fil de l'eau (vérification toutes les 10 minutes) ou **résumé** aux heures de ton choix.
- **Langue** : le plus rapide (français et anglais traduit, réglage par défaut), français uniquement, ou anglais sans traduction. Une même info reprise par plusieurs journaux n'est signalée qu'une fois.
- **Critères stricts**, entreprise par entreprise : seulement les événements majeurs (résultats, acquisitions, procès, enquêtes, changement de dirigeant, licenciements…), sans les analyses ni les questions.

Pour enregistrer, la page a besoin d'une clé GitHub limitée à ce dépôt (permission *Contents : Read and write*). La page explique comment la créer. La clé reste dans le navigateur de l'appareil et n'est envoyée qu'à GitHub. Les réglages sont stockés dans `docs/reglages.json`.

## Sources officielles

En plus de Google Actualités, la veille lit les annonces des entreprises elles-mêmes (champ `officiel` dans `config.toml`) : salle de presse d'Apple (français et anglais), communiqués de Nvidia, page des communiqués d'Airbus, et les pages de TotalEnergies, LVMH et Anthropic repérées par Google Actualités. Un communiqué de salle de presse déclenche toujours une alerte, marquée « 📢 officiel ».

## Tutoriel

La page présente un tutoriel à la première visite. Le bouton « ? » en bas à droite le relance. Dans le tutoriel, glisser vers la gauche passe à l'étape suivante, vers la droite revient à la précédente.
Sur téléphone, « Tout » (à droite de « Tes entreprises ») affiche toutes les entreprises suivies sur une page, triables par variation ou par nombre d'articles.
Dans les réglages et sur cette page, « Retour » en haut à gauche ou un glissement de gauche à droite ramène aux infos.

## Courbe en direct

Touche une entreprise : sa courbe s'ouvre sous les cartes (périodes 1J, 5J, 1M, 6M, 1A, 5A ; glisse le doigt dessus pour lire un cours).

- **Bitcoin** : prix Binance en temps réel, récupéré directement par ton téléphone.
- **Actions** : Yahoo Finance refuse les requêtes venant d'une autre page web. La courbe utilise donc les points relevés par la veille (un toutes les 5 minutes, mis à jour à chaque passage du robot) ; la pastille indique le décalage (« Différé de 20 min »).
- **Actions en direct (facultatif)** : héberge gratuitement le relais `relais/worker.js` sur Cloudflare Workers, puis mets son adresse dans `RELAIS` en haut du bloc « courbe en direct » de `docs/index.html`. Le relais n'accepte que les demandes venant de ta page.

Les cours de la Bourse de Paris arrivent chez Yahoo avec environ 15 minutes de décalage (constaté sur les données relevées).

## Modifier la liste des entreprises ou les mots-clés

Ouvre `config.toml` sur GitHub, clique sur le crayon, modifie, puis « Commit changes ». La veille se relance aussitôt.

- **Ajouter une entreprise** : copie un bloc `[[entreprise]]` complet et change les valeurs. Une entreprise ajoutée n'alerte pas sur ses anciens articles, seulement sur les suivants.
- **Trop d'alertes** : passe l'entreprise en `alertes = "aucune"`, ou retire des mots de `mots_cles_importants`.
- **Articles hors sujet** : ajoute des mots dans `exclure` (pour une entreprise ou pour toutes), ou un site dans `sources_exclues`.
- **Infos qui manquent** : ajoute des mots dans `doit_contenir` (le titre doit contenir au moins l'un d'eux).

## Réglages à faire une seule fois

1. **Secrets** : *Settings → Secrets and variables → Actions → onglet « Secrets » → New repository secret*
   - `TELEGRAM_BOT_TOKEN` : le token donné par @BotFather
   - `TELEGRAM_CHAT_ID` : ton identifiant de conversation (voir plus bas)
   - `NTFY_TOPIC` : le nom de ton canal ntfy
2. **Page web** : *Settings → Pages → Build and deployment → Source : Deploy from a branch → Branch : `main`, dossier `/docs` → Save*.
3. **Test** : onglet *Actions → Veille → Run workflow*. Dès qu'un canal est bien configuré, tu reçois un message « ✅ Veille connectée ».

### Trouver `TELEGRAM_CHAT_ID`

Envoie `/start` à ton bot, puis ouvre dans ton navigateur
`https://api.telegram.org/bot<TON_TOKEN>/getUpdates`
et repère le nombre après `"chat":{"id":`. C'est ton identifiant.

## Bon à savoir

- Le dépôt est public : n'importe qui peut voir la liste des entreprises suivies et les titres collectés. Les secrets, eux, restent invisibles.
- GitHub peut retarder les tâches programmées de quelques minutes. Il les met aussi en pause si un dépôt public reste longtemps sans activité : si les mises à jour s'arrêtent, relance la veille depuis l'onglet *Actions*.
- Une info est « importante » si son titre contient un mot de `mots_cles_importants`. C'est un tri automatique simple : il laisse passer des faux positifs et en rate parfois.
- Les articles appartiennent à leurs éditeurs ; la page ne montre que les titres et renvoie vers l'article d'origine.
- Rien ici n'est un conseil d'investissement.
