# mail-manager

Agent conversationnel de gestion de la boîte Gmail, construit avec le SDK Agents
de Mistral (`mistralai-agents==1.1.0`) et déployé comme agent géré sur Mistral Cloud.

## Ce que fait l'agent

- Il agit avec **votre connexion Gmail** (connecteur `gmail`, exécuté avec l'identité
  de l'utilisateur de la session — déploiement durci / on-behalf-of).
- Il résume les mails non lus ou récents, lit un fil complet, cherche par expéditeur,
  objet ou période.
- Il classe les messages avec les labels Gmail, et prépare des **brouillons** de
  réponses.

## Sécurité

- Aucune exécution de code arbitraire : seuls les outils du connecteur `gmail`
  sont disponibles (recherche, lecture, labels, brouillons, envoi).
- **Aucun envoi** (`send_email`, `send_draft`) sans confirmation explicite de
  l'utilisateur dans la conversation.
- Aucune suppression de label ni retrait en masse sans confirmation explicite.
- Les réponses ne citent que des faits réels tirés des mails : rien n'est inventé.
- Les questions de suivi réutilisent le contexte de la session (sessions durables).

## Structure

- `main.py` : définition de l'agent (modèle `mistral-medium-latest`, connecteur `gmail`).
- `tests/test_agent.py` : test du câblage et d'un tour de conversation (modèle scripté).

## En local

```bash
uv run --env-file ../../.env python main.py
MISTRAL_API_KEY=dummy uv run python -m unittest discover -s tests
```

## Déploiement géré

Le dépôt GitHub doit être connecté dans Mistral Studio, et le connecteur `gmail`
connecté par l'utilisateur. Le déploiement est durci automatiquement :

```bash
mistral agents deploy   # ou déploiement depuis Studio / MCP, build_directory = mail-agent
```

Tester ensuite dans Vibe via le lien affiché par le déploiement, ou :

```bash
mistral agents chat mail-manager
```
