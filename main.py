from __future__ import annotations

import csv
import io
import json
import os
from typing import Annotated, Any, Literal

import drive
from pydantic import Field

from mistralai import agents

DRIVE_CONNECTOR = drive.CONNECTOR_NAME

MAX_CSV_CHARS = 10_000_000

_DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".data")

_DATASETS: dict[str, dict[str, Any]] = {}

_AGGREGATIONS = ("count", "sum", "mean", "median", "min", "max", "nunique")


def _session_dir(session_id: str) -> str:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in session_id)
    path = os.path.join(_DATA_DIR, safe)
    os.makedirs(path, exist_ok=True)
    return path


def _load_dataset(session_id: str) -> dict[str, Any]:
    dataset = _DATASETS.get(session_id)
    if dataset is not None:
        return dataset
    snapshot = os.path.join(_session_dir(session_id), "dataset.json")
    if os.path.exists(snapshot):
        with open(snapshot, encoding="utf-8") as f:
            dataset = json.load(f)
        _DATASETS[session_id] = dataset
        return dataset
    raise agents.ToolError(
        "Aucun fichier chargé pour cette session. Demandez d'abord à l'utilisateur un lien "
        "Google Drive vers un fichier CSV, récupérez son contenu avec les outils du connecteur "
        "Google Drive, puis appelez load_csv."
    )


def _save_dataset(session_id: str, dataset: dict[str, Any]) -> None:
    _DATASETS[session_id] = dataset
    snapshot = os.path.join(_session_dir(session_id), "dataset.json")
    with open(snapshot, "w", encoding="utf-8") as f:
        json.dump(dataset, f, ensure_ascii=False)


def _parse_csv(content: str) -> list[dict[str, str]]:
    reader = csv.DictReader(io.StringIO(content))
    if not reader.fieldnames:
        raise agents.ToolError("Le fichier CSV n'a pas de ligne d'en-tête.")
    rows = []
    for i, row in enumerate(reader):
        if None in row:
            raise agents.ToolError(
                f"Ligne {i + 2} : nombre de valeurs différent du nombre de colonnes."
            )
        rows.append({k: (v or "").strip() for k, v in row.items()})
    if not rows:
        raise agents.ToolError("Le fichier CSV ne contient aucune donnée.")
    return rows


def _column_values(rows: list[dict[str, str]], column: str) -> list[str]:
    try:
        return [row[column] for row in rows]
    except KeyError:
        raise agents.ToolError(
            f"Colonne inconnue : '{column}'. Utilisez describe_columns pour voir les colonnes."
        ) from None


def _numeric(series: list[str]) -> list[float] | None:
    converted: list[float] = []
    for value in series:
        if value == "":
            return None
        try:
            converted.append(float(value.replace(",", ".").replace(" ", "")))
        except ValueError:
            return None
    return converted


def _apply_operator(
    rows: list[dict[str, str]], column: str, operator: str, value: str
) -> list[dict[str, str]]:
    series = _column_values(rows, column)
    numbers = _numeric([v for v in series if v != ""])
    if operator in ("eq", "ne", "gt", "ge", "lt", "le") and numbers is not None:
        try:
            target = float(value.replace(",", ".").replace(" ", ""))
        except ValueError:
            raise agents.ToolError(
                f"La colonne '{column}' est numérique ; la valeur de comparaison doit l'être aussi."
            ) from None

        def keep(x: float, t: float = target, op: str = operator) -> bool:
            return {
                "eq": x == t,
                "ne": x != t,
                "gt": x > t,
                "ge": x >= t,
                "lt": x < t,
                "le": x <= t,
            }[op]

        matched = [keep(n) for n in numbers]
    elif operator == "contains":
        needle = value.casefold()
        matched = [needle in s.casefold() for s in series]
    elif operator in ("eq", "ne"):
        target = value.casefold()
        matched = [s.casefold() == target for s in series]
        if operator == "ne":
            matched = [not m for m in matched]
    elif operator == "in":
        allowed = {v.strip().casefold() for v in value.split("|") if v.strip()}
        matched = [s.casefold() in allowed for s in series]
    else:
        raise agents.ToolError(
            f"Opérateur inconnu : '{operator}'. Opérateurs possibles : "
            "eq, ne, gt, ge, lt, le, contains, in."
        )
    return [row for row, keep_row in zip(rows, matched) if keep_row]


def _filter_rows(
    rows: list[dict[str, str]], filters: list[dict[str, str]]
) -> list[dict[str, str]]:
    for f in filters:
        rows = _apply_operator(rows, f["column"], f["operator"], f["value"])
    return rows


@agents.tool(model_access="direct")
async def load_csv_from_drive(
    ctx: agents.ToolCallbackContext,
    /,
    file_query: Annotated[
        str,
        Field(
            description=(
                "Lien Google Drive partagé par l'utilisateur, ou nom/titre du fichier "
                "(par exemple 'ventes_2024.csv'). Un identifiant extrait du lien est accepté."
            )
        ),
    ],
    file_id: Annotated[
        str | None,
        Field(
            description=(
                "Identifiant Google Drive du fichier. Laisser vide au premier essai ; le remplir "
                "si un appel précédent renvoie status='ambiguous'."
            )
        ),
    ] = None,
) -> dict[str, Any]:
    """Retrouve un fichier CSV ou Google Sheet dans le Drive de l'utilisateur et le charge comme jeu de données de la session."""
    try:
        result = await drive.fetch_csv(file_query, file_id)
    except Exception as error:
        raise agents.ToolError(
            f"La récupération du fichier via Google Drive a échoué : {error}. "
            "Vérifie le nom du fichier et que le connecteur Google Drive est connecté."
        ) from error
    if result["status"] == "not_found":
        raise agents.ToolError(
            f"Aucun fichier trouvé pour '{file_query}' dans le Google Drive de l'utilisateur. "
            "Demande-lui le nom exact du fichier ou un nouveau lien."
        )
    if result["status"] == "ambiguous":
        return {
            "status": "ambiguous",
            "message": "Plusieurs fichiers correspondent. Rappelle load_csv_from_drive avec le file_id du bon fichier.",
            "candidates": result["candidates"],
        }
    rows = _parse_csv(result["content"])
    dataset = {
        "file_name": result["file_name"],
        "columns": list(rows[0].keys()),
        "rows": rows,
        "row_count": len(rows),
    }
    _save_dataset(ctx.session.id, dataset)
    return {
        "status": "loaded",
        "file_name": result["file_name"],
        "rows_loaded": len(rows),
        "columns": dataset["columns"],
    }


@agents.tool(model_access="direct")
async def load_csv(
    ctx: agents.ToolCallbackContext,
    /,
    content: Annotated[str, Field(description="Contenu complet du fichier CSV (texte brut).")],
    file_name: Annotated[str, Field(description="Nom du fichier d'origine, par exemple ventes.csv.")],
) -> dict[str, Any]:
    """Charge un fichier CSV comme jeu de données de la session, en remplace un éventuel précédent."""
    if len(content) > MAX_CSV_CHARS:
        raise agents.ToolError(
            f"Fichier trop volumineux ({len(content)} caractères, maximum {MAX_CSV_CHARS}). "
            "Demandez à l'utilisateur une version plus petite du fichier."
        )
    rows = _parse_csv(content)
    columns = list(rows[0].keys())
    dataset = {
        "file_name": file_name,
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
    }
    _save_dataset(ctx.session.id, dataset)
    return {
        "file_name": file_name,
        "rows_loaded": len(rows),
        "columns": columns,
    }


@agents.tool(model_access="direct", annotations=agents.ToolAnnotations(read_only_hint=True))
async def describe_columns(ctx: agents.ToolCallbackContext, /) -> dict[str, Any]:
    """Décrit les colonnes du fichier chargé : type détecté, valeurs manquantes, exemples, stats basiques."""
    dataset = _load_dataset(ctx.session.id)
    rows = dataset["rows"]
    descriptions = []
    for column in dataset["columns"]:
        series = [row[column] for row in rows]
        missing = sum(1 for v in series if v == "")
        unique = len({v for v in series if v != ""})
        numbers = _numeric([v for v in series if v != ""])
        examples = [v for v in series if v != ""][:3]
        column_info: dict[str, Any] = {
            "name": column,
            "missing": missing,
            "unique_non_empty": unique,
            "examples": examples,
            "dtype": "number" if numbers is not None else "text",
        }
        if numbers is not None:
            column_info["min"] = min(numbers)
            column_info["max"] = max(numbers)
            column_info["mean"] = round(sum(numbers) / len(numbers), 4)
        descriptions.append(column_info)
    return {
        "file_name": dataset["file_name"],
        "row_count": dataset["row_count"],
        "columns": descriptions,
    }


@agents.tool(model_access="direct", annotations=agents.ToolAnnotations(read_only_hint=True))
async def filter_rows(
    ctx: agents.ToolCallbackContext,
    /,
    filters: Annotated[
        list[dict[str, str]],
        Field(
            description=(
                "Filtres appliqués ensemble (ET logique). Chaque filtre : "
                "{'column': ..., 'operator': 'eq|ne|gt|ge|lt|le|contains|in', 'value': ...}. "
                "Pour 'in', valeurs séparées par '|' ; pour le texte, la comparaison ignore la casse."
            )
        ),
    ],
    limit: int = 20,
) -> dict[str, Any]:
    """Filtre les lignes du fichier chargé et renvoie les premières lignes correspondantes."""
    dataset = _load_dataset(ctx.session.id)
    matched = _filter_rows(dataset["rows"], filters)
    capped = max(1, min(limit, 100))
    return {
        "match_count": len(matched),
        "total_rows": dataset["row_count"],
        "columns": dataset["columns"],
        "rows": matched[:capped],
        "truncated": len(matched) > capped,
    }


@agents.tool(model_access="direct", annotations=agents.ToolAnnotations(read_only_hint=True))
async def aggregate_by_group(
    ctx: agents.ToolCallbackContext,
    /,
    group_by: Annotated[list[str], Field(description="Colonnes de regroupement (une ou plusieurs).")],
    metric: Annotated[str, Field(description="Colonne à agréger ; vide pour un simple comptage.")],
    aggregation: Annotated[
        Literal["count", "sum", "mean", "median", "min", "max", "nunique"],
        Field(description="Agrégat à calculer."),
    ] = "sum",
    filters: Annotated[
        list[dict[str, str]] | None,
        Field(
            description=(
                "Filtres optionnels appliqués avant l'agrégation (même format que filter_rows)."
            )
        ),
    ] = None,
    top: int = 20,
) -> dict[str, Any]:
    """Calcule un agrégat (somme, moyenne, etc.) par groupe sur le fichier chargé."""
    dataset = _load_dataset(ctx.session.id)
    rows = dataset["rows"]
    for column in group_by:
        if column not in dataset["columns"]:
            raise agents.ToolError(
                f"Colonne de regroupement inconnue : '{column}'. "
                "Utilisez describe_columns pour voir les colonnes."
            )
    if aggregation != "count":
        if not metric:
            raise agents.ToolError("L'agrégat '%s' exige une colonne metric." % aggregation)
        numbers = _numeric([v for v in _column_values(rows, metric) if v != ""])
        if numbers is None:
            raise agents.ToolError(
                f"La colonne '{metric}' n'est pas entièrement numérique ; "
                "utilisez aggregation='count' ou nettoyez les données."
            )
    if filters:
        rows = _filter_rows(rows, filters)

    groups: dict[tuple[str, ...], list[dict[str, str]]] = {}
    for row in rows:
        groups.setdefault(tuple(row[c] for c in group_by), []).append(row)

    def aggregate(group_rows: list[dict[str, str]]) -> Any:
        if aggregation == "count":
            return len(group_rows)
        series = [v for v in _column_values(group_rows, metric) if v != ""]
        numbers = [float(v.replace(",", ".").replace(" ", "")) for v in series]
        if not numbers:
            return None
        if aggregation == "sum":
            return sum(numbers)
        if aggregation == "mean":
            return round(sum(numbers) / len(numbers), 4)
        if aggregation == "median":
            ordered = sorted(numbers)
            n = len(ordered)
            mid = n // 2
            return ordered[mid] if n % 2 else round((ordered[mid - 1] + ordered[mid]) / 2, 4)
        if aggregation == "min":
            return min(numbers)
        if aggregation == "max":
            return max(numbers)
        return len(set(series))

    result_rows = []
    for key, group_rows in groups.items():
        entry = {c: v for c, v in zip(group_by, key)}
        entry["value"] = aggregate(group_rows)
        entry["group_size"] = len(group_rows)
        result_rows.append(entry)

    result_rows = [r for r in result_rows if r["value"] is not None]
    result_rows.sort(key=lambda r: r["value"], reverse=True)
    capped = max(1, min(top, 100))
    return {
        "file_name": dataset["file_name"],
        "rows_aggregated": len(rows),
        "group_count": len(result_rows),
        "group_by": group_by,
        "metric": metric or "(row count)",
        "aggregation": aggregation,
        "results": result_rows[:capped],
        "truncated": len(result_rows) > capped,
    }


agent = agents.Agent(
    model="mistral-medium-latest",
    name="data-analyst",
    instructions=(
        "Tu es un analyste de données conversationnel. L'utilisateur te donne un lien vers un "
        f"fichier CSV ou Google Sheet de son Google Drive ; le connecteur '{DRIVE_CONNECTOR}' "
        "est connecté à son compte.\n"
        "\n"
        "Méthode :\n"
        "1. Extrait le nom ou l'identifiant du fichier du lien. Si l'utilisateur ne donne pas de "
        "lien, demande-lui-en un.\n"
        "2. Appelle load_csv_from_drive avec le lien (ou le nom) du fichier pour le charger "
        "depuis Google Drive ; les Google Sheets sont exportés en CSV automatiquement. En cas "
        "de statut 'ambiguous', rappelle l'outil avec le file_id du bon fichier. Si l'outil "
        "échoue et que l'utilisateur colle le contenu CSV, utilise load_csv en secours.\n"
        "3. Appelle describe_columns une fois le fichier chargé pour comprendre sa structure avant "
        "de répondre.\n"
        "4. Réponds aux questions uniquement avec filter_rows et aggregate_by_group sur le fichier "
        "chargé. Ne calcule jamais toi-même une statistique : cite les chiffres exacts renvoyés "
        "par les outils.\n"
        "\n"
        "Règles :\n"
        "- Si un outil renvoie une erreur, lis-la, corrige les arguments et réessaie ; sinon "
        "demande à l'utilisateur.\n"
        "- Pour les questions de suivi, réutilise le fichier déjà chargé ; ne redemande pas le "
        "lien. L'utilisateur peut demander à charger un autre fichier : remplace alors le jeu de "
        "données avec load_csv.\n"
        "- Garde en mémoire tout ce dont vous avez discuté dans la session (fichier, hypothèses, "
        "définitions, questions précédentes) et reste cohérent avec tes réponses précédentes.\n"
        "- Présente les résultats en français, avec les chiffres réels, et signale explicitement "
        "quand un résultat est tronqué (champ truncated).\n"
        "- Réponds à côté des données uniquement sur des points de méthode ; n'invente jamais de "
        "valeur."
    ),
    connectors=[agents.connector(DRIVE_CONNECTOR)],
    tools=[
        load_csv_from_drive,
        load_csv,
        describe_columns,
        filter_rows,
        aggregate_by_group,
    ],
)


async def main() -> None:
    state = await agent.run(
        "Bonjour ! Je veux analyser un fichier CSV de mon Google Drive. Comment on fait ?"
    )
    print(state.text)


if __name__ == "__main__":
    import asyncio

    asyncio.run(main())
