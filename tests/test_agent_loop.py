import asyncio
import os
import shutil
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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
