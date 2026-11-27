# data-analyst

Agent analyste de données conversationnel, construit avec le SDK Agents de Mistral
(`mistralai-agents==1.1.0`) et déployé comme agent géré sur Mistral Cloud.

## Ce que fait l'agent

- L'utilisateur partage un lien vers un fichier CSV de son Google Drive.
- L'agent retrouve le fichier via la connexion Google Drive de l'utilisateur
  (connecteur `google_drive_mcp`, exécuté avec l'identité de l'utilisateur de la
  session — déploiement durci / on-behalf-of).
- Il charge le fichier dans un jeu de données propre à la session, puis répond aux
  questions avec des chiffres réels calculés par des outils fixes.

## Outils fixes (aucune exécution de code arbitraire)

| Outil | Rôle |
| --- | --- |
| `load_csv_from_drive` | Retrouve un fichier CSV dans le Drive de l'utilisateur, télécharge son contenu via la passerelle de connecteurs et le charge en session. |
| `load_csv` | Secours : charge un CSV fourni sous forme de texte. |
| `describe_columns` | Décrit les colonnes : type détecté, valeurs manquantes, uniques, exemples, min/max/moyenne. |
| `filter_rows` | Filtre les lignes (opérateurs `eq`, `ne`, `gt`, `ge`, `lt`, `le`, `contains`, `in`) et renvoie les premières correspondances. |
| `aggregate_by_group` | Calcule `count`, `sum`, `mean`, `median`, `min`, `max` ou `nunique` par groupe, avec filtres optionnels. |

Tous les outils sont exposés avec `model_access="direct"` : le modèle les appelle
comme des fonctions classiques et ne calcule jamais une statistique lui-même.
Le jeu de données est mis en cache par session (mémoire + instantané sur disque du
worker), donc les questions de suivi réutilisent le fichier chargé sans le
redemander.

## Structure

- `main.py` : définition de l'agent et des outils.
- `drive.py` : accès à la passerelle de connecteurs Mistral (découverte des outils
  du connecteur Drive à l'exécution, recherche du fichier, téléchargement du CSV).
- `tests/` : tests unitaires des outils et de la boucle de l'agent (modèle scripté,
  sans clé API).

## En local

```bash
uv run --env-file .env python main.py     # un tour de démonstration
uv run --env-file .env agents chat        # conversation interactive
MISTRAL_API_KEY=... uv run python -m unittest discover -s tests
```

`.env` doit contenir `MISTRAL_API_KEY=<clé avec accès Workflows>`.

## Déploiement géré

Prérequis :

1. Le projet est poussé sur un dépôt GitHub, et le connecteur GitHub est connecté
   dans Mistral Studio (la plateforme clone le dépôt par ce connecteur).
2. Le connecteur `google_drive_mcp` est connecté par l'utilisateur dans
   Mistral Studio (l'agent agit avec la connexion de l'utilisateur de session).
3. `MISTRAL_API_KEY` appartient à un utilisateur avec un rôle workspace donnant
   accès aux Workflows (Developer ou Workspace Contributor).

```bash
git push
mistral agents deploy
```

Le déploiement est durci automatiquement (l'agent agit au nom de l'utilisateur de
session). Tester ensuite :

```bash
mistral agents chat data-analyst
```

L'agent est aussi disponible dans Vibe via le lien affiché par le déploiement
(`chat.mistral.ai/managed-agents/data-analyst?...`) et par programmation avec
`agents.Agent.load_from(agent_name="data-analyst")`.
