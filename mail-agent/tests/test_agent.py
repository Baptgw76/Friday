import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main  # noqa: E402
from mistralai import agents  # noqa: E402


class TestAgentDefinition(unittest.TestCase):
    def test_agent_wiring(self) -> None:
        self.assertEqual(main.agent.name, "mail-manager")
        self.assertEqual(main.GMAIL_CONNECTOR, "gmail")
        self.assertTrue(main.agent.instructions)

    def test_turn_with_reply(self) -> None:
        probe = main.agent.override(
            model=agents.testing.ScriptedModel(
                [
                    agents.testing.reply(
                        "Aucun mail non lu trouvé dans votre boîte."
                    )
                ]
            )
        )
        state = asyncio.run(probe.run("Résume mes mails non lus"))
        self.assertIsInstance(state, agents.Completed)
        self.assertIn("mail non lu", state.text)


if __name__ == "__main__":
    unittest.main()
