import asyncio
import json
import os
import shutil
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main  # noqa: E402

CSV = (
    "produit,region,unites,prix_unitaire\n"
    "Clavier,Europe,10,29.9\n"
    "Clavier,Europe,5,29.9\n"
    "Souris,Europe,20,15.5\n"
    "Souris,Asie,7,16.0\n"
    "Écran,Asie,3,199.0\n"
    "Écran,Amérique,8,205.5\n"
)


class TestTools(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        shutil.rmtree(main._DATA_DIR, ignore_errors=True)
        main._DATASETS.clear()

    async def test_load_describe_filter_aggregate(self) -> None:
        loaded = await main.load_csv(CSV, "ventes.csv")
        self.assertEqual(loaded["rows_loaded"], 6)
        self.assertEqual(loaded["columns"], ["produit", "region", "unites", "prix_unitaire"])

        desc = await main.describe_columns()
        self.assertEqual(desc["row_count"], 6)
        by_name = {c["name"]: c for c in desc["columns"]}
        self.assertEqual(by_name["unites"]["dtype"], "number")
        self.assertEqual(by_name["produit"]["dtype"], "text")

        filtered = await main.filter_rows(
            [{"column": "region", "operator": "eq", "value": "europe"}]
        )
        self.assertEqual(filtered["match_count"], 3)

        numeric = await main.filter_rows(
            [{"column": "unites", "operator": "ge", "value": "10"}]
        )
        self.assertEqual(numeric["match_count"], 2)

        contains = await main.filter_rows(
            [{"column": "produit", "operator": "contains", "value": "cla"}]
        )
        self.assertEqual(contains["match_count"], 2)

        in_filter = await main.filter_rows(
            [{"column": "region", "operator": "in", "value": "Asie|Amérique"}]
        )
        self.assertEqual(in_filter["match_count"], 3)

        agg = await main.aggregate_by_group(["produit"], "unites", "sum")
        values = {r["produit"]: r["value"] for r in agg["results"]}
        self.assertEqual(values, {"Clavier": 15.0, "Souris": 27.0, "Écran": 11.0})
        self.assertEqual(agg["rows_aggregated"], 6)
        self.assertEqual(agg["results"][0]["produit"], "Souris")

        agg_filtered = await main.aggregate_by_group(
            ["produit"], "unites", "sum",
            filters=[{"column": "region", "operator": "ne", "value": "europe"}],
        )
        values_f = {r["produit"]: r["value"] for r in agg_filtered["results"]}
        self.assertEqual(values_f, {"Écran": 11.0, "Souris": 7.0})

        count = await main.aggregate_by_group(["region"], "", "count")
        counts = {r["region"]: r["value"] for r in count["results"]}
        self.assertEqual(counts, {"Europe": 3, "Asie": 2, "Amérique": 1})

    async def test_no_file_loaded(self) -> None:
        with self.assertRaises(main.agents.ToolError):
            await main.describe_columns()

    async def test_reloading_replaces_dataset(self) -> None:
        await main.load_csv(CSV, "a.csv")
        await main.load_csv("x,y\n1,2\n", "b.csv")
        desc = await main.describe_columns()
        self.assertEqual(desc["file_name"], "b.csv")
        self.assertEqual(desc["row_count"], 1)

    async def test_snapshot_restored_from_disk(self) -> None:
        await main.load_csv(CSV, "ventes.csv")
        main._DATASETS.clear()
        desc = await main.describe_columns()
        self.assertEqual(desc["row_count"], 6)


if __name__ == "__main__":
    unittest.main()
