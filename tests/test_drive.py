import asyncio
import base64
import json
import unittest
from unittest import mock

sys_path = __import__("os").path.dirname(__import__("os").path.dirname(__file__))
import sys  # noqa: E402

sys.path.insert(0, sys_path)

import drive  # noqa: E402

CSV_CONTENT = "produit,unites\nClavier,10\n"


def _fake_result(payload: dict) -> object:
    text = json.dumps(payload)
    return type("R", (), {"content": [type("B", (), {"text": text})()]})()


class TestDrive(unittest.TestCase):
    def test_extract_file_id_from_url(self) -> None:
        url = (
            "https://docs.google.com/spreadsheets/d/"
            "1Inhj2h5sRQPjswgDE0a6tiv20sQ5t1LYIEutVs1wN6c/edit"
        )
        self.assertEqual(
            drive.extract_file_id(url), "1Inhj2h5sRQPjswgDE0a6tiv20sQ5t1LYIEutVs1wN6c"
        )
        self.assertIsNone(drive.extract_file_id("ventes.csv"))

    def test_decode_content_base64(self) -> None:
        encoded = base64.b64encode(CSV_CONTENT.encode()).decode()
        self.assertEqual(drive._decode_content({"content": encoded}), CSV_CONTENT)
        self.assertEqual(drive._decode_content(CSV_CONTENT), CSV_CONTENT)

    def test_query_stem(self) -> None:
        self.assertEqual(drive._query_stem("Mes Ventes.csv"), "Mes Ventes")
        self.assertEqual(drive._query_stem("planning.xlsx"), "planning")

    def test_select_candidate(self) -> None:
        entries = [
            {"id": "a", "title": "ventes 2024", "mime_type": "application/vnd.google-apps.spreadsheet"},
            {"id": "b", "title": "ventes 2023", "mime_type": "text/csv"},
        ]
        picked = drive._select_candidate(entries, "ventes 2023")
        self.assertEqual(picked[0], "b")
        csv_pref = drive._select_candidate(entries, "ventes")
        self.assertEqual(csv_pref[0], "b")
        ambiguous = drive._select_candidate(
            [
                {"id": "c", "title": "ventes nord.csv", "mime_type": "text/csv"},
                {"id": "d", "title": "ventes sud.csv", "mime_type": "text/csv"},
            ],
            "ventes",
        )
        self.assertEqual(ambiguous.get("status"), "ambiguous")
        self.assertEqual(len(ambiguous["candidates"]), 2)
        self.assertEqual(drive._select_candidate([], "x"), {})


class TestFetchCsv(unittest.IsolatedAsyncioTestCase):
    async def test_fetch_by_query_single_match(self) -> None:
        encoded = base64.b64encode(CSV_CONTENT.encode()).decode()
        search_result = _fake_result(
            {"files": [{"id": "f1", "title": "ventes.csv", "mime_type": "text/csv"}]}
        )
        download_result = _fake_result(
            {"id": "f1", "title": "ventes.csv", "mime_type": "text/csv", "content": encoded}
        )

        async def fake_call(tool_name, arguments):
            return search_result if tool_name == drive.SEARCH_TOOL else download_result

        with mock.patch.object(drive, "_call", side_effect=fake_call):
            result = await drive.fetch_csv("ventes.csv")
        self.assertEqual(result["status"], "loaded")
        self.assertEqual(result["file_name"], "ventes.csv")
        self.assertEqual(result["content"], CSV_CONTENT)

    async def test_fetch_not_found(self) -> None:
        async def fake_call(tool_name, arguments):
            return _fake_result({"files": []})

        with mock.patch.object(drive, "_call", side_effect=fake_call):
            result = await drive.fetch_csv("inconnu.csv")
        self.assertEqual(result["status"], "not_found")

    async def test_fetch_by_file_id_rejects_xlsx(self) -> None:
        async def fake_call(tool_name, arguments):
            return _fake_result(
                {
                    "id": "f2",
                    "title": "tableau.xlsx",
                    "mime_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                }
            )

        with mock.patch.object(drive, "_call", side_effect=fake_call):
            with self.assertRaises(RuntimeError):
                await drive.fetch_csv("tableau.xlsx", file_id="f2")


if __name__ == "__main__":
    unittest.main()
