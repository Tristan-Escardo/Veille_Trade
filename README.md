# Veille boursière

Toutes les heures, GitHub récupère les derniers articles de Google Actualités sur les entreprises de `config.toml`, met à jour la page web et envoie une alerte (Telegram et ntfy) quand une info importante tombe.

Tout tourne sur GitHub, gratuitement, même quand ton ordinateur est éteint.

## Modifier la liste des entreprises

Ouvre `config.toml` sur GitHub, clique sur le crayon, modifie, puis « Commit changes ». La veille se relance aussitôt.
Une entreprise ajoutée n'envoie pas d'alerte pour ses anciens articles, seulement pour les suivants.

## Réglages à faire une seule fois

1. **Secrets** : *Settings → Secrets and variables → Actions → New repository secret*
   - `TELEGRAM_BOT_TOKEN` : le token donné par @BotFather
   - `TELEGRAM_CHAT_ID` : ton identifiant de conversation (voir plus bas)
   - `NTFY_TOPIC` : le nom de ton canal ntfy
2. **Page web** : *Settings → Pages → Build and deployment → Source : Deploy from a branch → Branch : `main`, dossier `/docs` → Save*.
   La page est ensuite à l'adresse https://tristan-escardo.github.io/Veille_Trade/
3. **Premier lancement** : onglet *Actions → Veille → Run workflow*.

### Trouver `TELEGRAM_CHAT_ID`

Envoie `/start` à ton bot, puis ouvre dans ton navigateur
`https://api.telegram.org/bot<TON_TOKEN>/getUpdates`
et repère le nombre après `"chat":{"id":`. C'est ton identifiant.

## Bon à savoir

- Le dépôt est public : n'importe qui peut voir la liste des entreprises suivies et les titres collectés. Les secrets, eux, restent invisibles.
- GitHub peut retarder les tâches programmées de quelques minutes à certaines heures.
- Une info est « importante » si son titre contient un mot de `mots_cles_importants` (dans `config.toml`). Ajoute ou retire des mots pour recevoir plus ou moins d'alertes.
- Les articles appartiennent à leurs éditeurs ; la page ne montre que les titres et renvoie vers l'article d'origine.
- Rien ici n'est un conseil d'investissement.
