"""Bench mode tests against the faithful Ollama stub.

The stub answers deterministically ("stub answer: I received your
message about '<prompt>'."), so expected outputs are known exactly and
the score arithmetic is testable end to end.
"""

import base64
import hashlib
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from stub_ollama import STUB_DIGEST_HEX, STUB_MODEL, serve_in_thread  # noqa: E402

from zambo_local.bench import BenchError, bench_checks, load_dataset, run_bench  # noqa: E402
from zambo_local.canonical import canonical_b64, canonical_json  # noqa: E402
from zambo_local.ollama_client import ReceiptedOllama  # noqa: E402
from zambo_local.store import ReceiptStore  # noqa: E402
from zambo_local.verify import FAIL, verify_receipt  # noqa: E402


def _payload(receipt):
    return json.loads(base64.b64decode(receipt["canonical_bytes"]))


class BenchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server, cls.base_url = serve_in_thread()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = ReceiptStore(os.path.join(self.tmp.name, "receipts.jsonl"))
        self.client = ReceiptedOllama(base_url=self.base_url, store=self.store)

    def tearDown(self):
        self.tmp.cleanup()

    def _write_dataset(self, lines, name="prompts.jsonl"):
        path = os.path.join(self.tmp.name, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
        return path

    def test_dataset_loading_shapes(self):
        path = self._write_dataset(
            [
                '"plain prompt"',
                '{"prompt": "with expected", "expected": "answer"}',
                "",
                '{"prompt": "no expected"}',
            ]
        )
        items, file_hash = load_dataset(path)
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0], {"prompt": "plain prompt", "expected": None})
        self.assertEqual(items[1]["expected"], "answer")
        with open(path, "rb") as handle:
            self.assertEqual(
                file_hash, "sha256:" + hashlib.sha256(handle.read()).hexdigest()
            )

    def test_dataset_loading_rejects_bad_items(self):
        path = self._write_dataset(['{"nope": 1}'])
        with self.assertRaises(BenchError):
            load_dataset(path)

    def test_bench_run_scores_and_verifies(self):
        path = self._write_dataset(
            [
                json.dumps(
                    {
                        "prompt": "alpha",
                        "expected": "stub answer: I received your message about 'alpha'.",
                    }
                ),
                json.dumps(
                    {"prompt": "beta", "expected": "a wrong expectation"}
                ),
                json.dumps({"prompt": "gamma"}),
            ]
        )
        receipt = run_bench(
            self.client,
            model=STUB_MODEL,
            dataset_path=path,
            hardware_class="test bench, cpu-only",
            options={"temperature": 0},
        )
        self.assertEqual(receipt["tool"]["name"], "ollama_bench")
        self.assertEqual(
            receipt["execution_context"]["model"]["digest"],
            "sha256:" + STUB_DIGEST_HEX,
        )
        self.assertEqual(
            receipt["execution_context"]["hardware"]["class"],
            "test bench, cpu-only",
        )
        payload = _payload(receipt)
        bench = payload["inputs"]["bench"]
        self.assertEqual(bench["dataset_file"], "prompts.jsonl")
        with open(path, "rb") as handle:
            self.assertEqual(
                bench["dataset_sha256"],
                "sha256:" + hashlib.sha256(handle.read()).hexdigest(),
            )
        self.assertEqual(bench["hardware_class"], "test bench, cpu-only")
        self.assertEqual(len(bench["items"]), 3)
        outputs = payload["outputs"]
        self.assertEqual(outputs["items_run"], 3)
        self.assertEqual(outputs["score"]["matched"], 1)
        self.assertEqual(outputs["score"]["scored"], 2)
        self.assertAlmostEqual(outputs["score"]["fraction"], 0.5)
        self.assertEqual(
            [i["match"] for i in outputs["items"]], [True, False, None]
        )
        # Generic envelope verification passes.
        result = verify_receipt(receipt)
        self.assertTrue(
            result.passed, msg=[(c.name, c.detail) for c in result.checks]
        )
        # Bench recomputation passes.
        checks = bench_checks(receipt)
        self.assertTrue(
            all(c.status != FAIL for c in checks),
            msg=[(c.name, c.detail) for c in checks],
        )
        # The receipt landed in the store.
        self.assertIsNotNone(self.store.get(receipt["id"]))

    def test_bench_no_expected_outputs_no_score(self):
        path = self._write_dataset([json.dumps({"prompt": "alpha"})])
        receipt = run_bench(
            self.client,
            model=STUB_MODEL,
            dataset_path=path,
            hardware_class="test bench",
        )
        payload = _payload(receipt)
        self.assertIsNone(payload["outputs"]["score"])
        not_checked = " ".join(receipt["negative_record"]["not_checked"])
        self.assertIn("no score was computed", not_checked)
        self.assertIn("operator supplied", not_checked)
        checks = bench_checks(receipt)
        self.assertTrue(all(c.status != FAIL for c in checks))

    def test_bench_tampered_output_fails_bench_checks(self):
        path = self._write_dataset(
            [
                json.dumps(
                    {
                        "prompt": "alpha",
                        "expected": "stub answer: I received your message about 'alpha'.",
                    }
                )
            ]
        )
        receipt = run_bench(
            self.client,
            model=STUB_MODEL,
            dataset_path=path,
            hardware_class="test bench",
        )
        payload = _payload(receipt)
        payload["outputs"]["items"][0]["output"] = "forged output"
        receipt["canonical_bytes"] = canonical_b64(canonical_json(payload))
        checks = bench_checks(receipt)
        bench_items = [c for c in checks if c.name == "bench_items"]
        self.assertEqual(len(bench_items), 1)
        self.assertEqual(bench_items[0].status, FAIL)
        # And the envelope output commitment fails too.
        self.assertFalse(verify_receipt(receipt).passed)

    def test_bench_tampered_score_fails_bench_checks(self):
        path = self._write_dataset(
            [json.dumps({"prompt": "alpha", "expected": "wrong"})]
        )
        receipt = run_bench(
            self.client,
            model=STUB_MODEL,
            dataset_path=path,
            hardware_class="test bench",
        )
        payload = _payload(receipt)
        payload["outputs"]["score"]["matched"] = 1
        payload["outputs"]["score"]["fraction"] = 1.0
        receipt["canonical_bytes"] = canonical_b64(canonical_json(payload))
        # Re-bind the output commitment so only the bench recomputation
        # can catch the forged score.
        from zambo_local.canonical import sha256_tag

        receipt["output_hash"] = sha256_tag(canonical_json(payload))
        from zambo_local.receipt import compute_metadata_hash

        receipt["metadata_hash"] = compute_metadata_hash(receipt)
        self.assertTrue(verify_receipt(receipt).passed)
        checks = bench_checks(receipt)
        bench_items = [c for c in checks if c.name == "bench_items"]
        self.assertEqual(bench_items[0].status, FAIL)


if __name__ == "__main__":
    unittest.main()
