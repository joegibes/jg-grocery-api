"""Offline checks for the installed skill's command contract."""
import io
import json
import os
import sys
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/kroger-grocery/scripts"))
import kroger

ARGS = Namespace(store="01234567", limit=5)


class GroceryTests(unittest.TestCase):
    def test_whole_list_preserves_order_duplicates_and_failure(self):
        terms = ["eggs", "milk", "eggs", "pears"] + [f"item {i}" for i in range(11)]

        def api(path, auth, body=None):
            if path.startswith("connect/"):
                self.assertEqual(body, b"grant_type=client_credentials&scope=product.compact")
                return {"access_token": "mock-access"}
            self.assertEqual(auth, "Bearer mock-access")
            query = parse_qs(urlsplit(path).query)
            self.assertEqual(query["filter.locationId"], [ARGS.store])
            term = query["filter.term"][0]
            if term == "pears":
                raise kroger.LookupFailure("Kroger HTTP 503")
            return {"data": [{"description": term}]}

        with patch.dict(os.environ, KROGER_CLIENT_ID="dummy", KROGER_CLIENT_SECRET="dummy"), \
                patch.object(sys, "stdin", io.StringIO(json.dumps(terms))), \
                patch.object(sys, "argv", ["kroger.py", "list", "--store", ARGS.store]), \
                patch.object(kroger, "request", side_effect=api) as send:
            output = kroger.main()
        self.assertEqual(sum(c.args[0].startswith("connect/") for c in send.call_args_list), 1)
        self.assertEqual(send.call_count, 1 + len(set(terms)))
        self.assertNotIn("mock-access", json.dumps(output))
        rows = output["results"]
        self.assertEqual([row["query"] for row in rows], terms)
        self.assertEqual(rows[3]["status"], "failed")
        self.assertEqual(rows[-1]["matches"][0]["description"], terms[-1])
        self.assertEqual(rows[0], rows[2])

    def test_exact_barcode_with_leading_zeros(self):
        with patch.object(kroger, "request", return_value={"data": [
            {"upc": "0012345678901"}, {"upc": "0012345678902"}
        ]}) as send:
            result = kroger.search("012345678901", ARGS, "fake")
            self.assertIn("filter.productId=0012345678901", send.call_args.args[0])
            self.assertEqual([m["upc"] for m in result["matches"]], ["0012345678901"])
            self.assertEqual(kroger.search("0012345678999", ARGS, "fake")["status"], "no_match")

    def test_sparse_and_multiple_shelf_data(self):
        shelves = [{"number": "2", "side": "L"}, {"description": "Produce"}]
        result = kroger.product({"aisleLocations": shelves, "items": [
            {"fulfillment": {"inStore": True}},
            {"inventory": {"stockLevel": "LOW"}, "price": {"regular": 4, "promo": 3}},
        ]})
        self.assertEqual(result["aisleLocations"], shelves)
        first, second = result["items"]
        self.assertIsNone(first["stockLevel"])
        self.assertTrue(first["inStore"])
        self.assertIsNone(first["regular"])
        self.assertEqual((second["stockLevel"], second["promo"]), ("LOW", 3))
        self.assertIsNone(kroger.product({})["aisleLocations"])

    def test_invalid_list_never_authenticates(self):
        with patch.object(sys, "argv", ["kroger.py", "list", "--store", ARGS.store]), \
                patch.object(sys, "stdin", io.StringIO('[123]')), \
                patch.object(sys, "stderr", io.StringIO()), patch.object(kroger, "login") as login:
            with self.assertRaises(SystemExit):
                kroger.main()
            login.assert_not_called()

    def test_error_redaction_and_retry_bound(self):
        for status, attempts in [(401, 1), (503, 3), (429, 3)]:
            with self.subTest(status=status), patch.object(kroger, "build_opener") as opener, \
                    patch.object(kroger.time, "sleep"):
                send = opener.return_value.open
                send.side_effect = HTTPError("url", status, "private response", {}, None)
                with self.assertRaises(kroger.LookupFailure) as error:
                    kroger.request("products", "private authorization")
                self.assertEqual(str(error.exception), f"Kroger HTTP {status}")
                self.assertEqual(send.call_count, attempts)

    def test_empty_results_differ_from_malformed_response(self):
        with patch.object(kroger, "request", side_effect=[{"data": []}, {}]):
            self.assertEqual(kroger.search("milk", ARGS, "fake")["status"], "no_match")
            self.assertEqual(kroger.search("milk", ARGS, "fake")["status"], "failed")

    def test_store_search_keeps_id_and_distinguishes_fuel(self):
        args = Namespace(zip="12345", id=None, limit=3)
        with patch.object(kroger, "request", return_value={"data": [
            {"name": "Kroger Fuel", "locationId": "00123456", "departments": [{"name": "Gas Station"}]},
            {"name": "Kroger", "locationId": "00123457", "departments": [{"name": "Bakery"}]},
        ]}) as send:
            rows = kroger.stores(args, "fake")
            self.assertIn("filter.zipCode.near=12345", send.call_args.args[0])
            self.assertEqual(rows[0]["locationId"], "00123456")
            self.assertEqual(rows[1]["departments"], ["Bakery"])
