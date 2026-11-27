import asyncio
import os
import shutil
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import drive  # noqa: E402
import main  # noqa: E402
from mistralai import agents  # noqa: E402

CSV = (
    "produit,region,unites\n"
    "Clavier,Europe,10\n"
    "Souris,Asie,20\n"
)


class TestAgentLoop(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        shutil.rmtree(main._DATA_DIR, ignore_errors=True)
        main._DATASETS.clear()

    async def test_turn_with_tool_calls(self) -> None:
        probe = main.agent.override(
            model=agents.testing.ScriptedModel(
                [
                    agents.testing.call(
                        "load_csv",
                        content=CSV,
                        file_name="ventes.csv",
                    ),
                    agents.testing.call("describe_columns"),
                    agents.testing.reply("Fichier chargé : 2 lignes, 3 colonnes."),
                ]
            )
        )
        state = await probe.run("Analyse le fichier ventes.csv")
        self.assertIsInstance(state, agents.Completed)
        self.assertIn("2 lignes", state.text)
        names = [call.name for call in state.tool_calls]
        self.assertEqual(names, ["client.load_csv", "client.describe_columns"])

    async def test_turn_loads_from_drive(self) -> None:
        async def fake_fetch(file_query: str, file_id: str | None = None) -> dict:
            return {
                "status": "loaded",
                "file_name": "ventes.csv",
                "content": "produit,unites\nClavier,10\nSouris,20\n",
            }

        probe = main.agent.override(
            model=agents.testing.ScriptedModel(
                [
                    agents.testing.call("load_csv_from_drive", file_query="ventes.csv"),
                    agents.testing.call(
                        "aggregate_by_group",
                        group_by=["produit"],
                        metric="unites",
                        aggregation="sum",
                    ),
                    agents.testing.reply("Souris : 20 unités, Clavier : 10 unités."),
                ]
            )
        )
        with mock.patch.object(drive, "fetch_csv", side_effect=fake_fetch):
            state = await probe.run("Analyse le fichier ventes.csv de mon Drive")
        self.assertIsInstance(state, agents.Completed)
        self.assertIn("20", state.text)
        names = [call.name for call in state.tool_calls]
        self.assertEqual(names, ["client.load_csv_from_drive", "client.aggregate_by_group"])
