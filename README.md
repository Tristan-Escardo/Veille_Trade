# Veille boursière

Toutes les heures, GitHub récupère les derniers articles de Google Actualités (français et anglais) sur les entreprises de `config.toml`. Il filtre le bruit, met à jour la page web et envoie **une alerte groupée** (Telegram et ntfy) quand une info importante tombe.

**Page web : https://tristan-escardo.github.io/Veille_Trade/**

Tout tourne sur GitHub, gratuitement, même quand ton ordinateur est éteint.

## Modifier la liste ou les réglages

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
