#!/usr/bin/env python3
"""Unit tests for the chained daily SECOP II snapshot pipeline."""

import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import daily as daily_mod  # noqa: E402


class DailyPipelineTests(unittest.TestCase):
    def test_daily_chains_incremental_and_longitudinal_atomically(self):
        with TemporaryDirectory() as tmp:
            target = Path(tmp)
            # Pre-seed an existing historical ledger record to verify seed preservation.
            (target / "contracts_ledger.json").write_text(
                json.dumps(
                    {
                        "C-OLD-1": {
                            "id": "C-OLD-1",
                            "entidad": "Entidad Historica",
                            "nitEntidad": "800111222",
                            "modalidad": "Contratacion directa",
                            "valor": 15000000,
                            "fechaFirma": "2026-12-01",
                            "unspscPrefixes": ["801116"],
                        }
                    }
                ),
                encoding="utf-8",
            )

            def fake_extract_main():
                stage = daily_mod.extract.OUTPUT_DIR
                (stage / "entity_risk_summary.json").write_text(
                    json.dumps({"entities": {"Entidad A": {"contractCount": 2}}}),
                    encoding="utf-8",
                )
                (stage / "price_benchmarks.json").write_text(
                    json.dumps({"benchmarks": {"801116": {"count": 2}}}),
                    encoding="utf-8",
                )
                (stage / "tenders_latest.json").write_text(
                    json.dumps({"tenders": [{"ocid": "ocds-1"}]}),
                    encoding="utf-8",
                )
                return [1000000.0, 2000000.0], 2, 1

            def fake_benford(*_args, **_kwargs):
                return json.dumps({"sample_size": 2, "excluded": 0, "chi_square": 1.2})

            def fake_incremental(output_dir, now=None):
                ledger_path = Path(output_dir) / "contracts_ledger.json"
                existing = json.loads(ledger_path.read_text(encoding="utf-8"))
                self.assertIn("C-OLD-1", existing)
                existing["C-NEW-1"] = {
                    "id": "C-NEW-1",
                    "entidad": "Entidad Nueva",
                    "nitEntidad": "900333444",
                    "modalidad": "Licitacion publica",
                    "valor": 25000000,
                    "fechaFirma": "2027-01-01",
                    "unspscPrefixes": ["801116"],
                }
                ledger_path.write_text(json.dumps(existing), encoding="utf-8")
                (Path(output_dir) / "tenders_ledger.json").write_text(
                    json.dumps({"ocds-1": {"ocid": "ocds-1"}}), encoding="utf-8"
                )
                (Path(output_dir) / "incremental_state.json").write_text(
                    json.dumps({"cursors": {"secop_ii": "2027-01-01T00:00:00"}}),
                    encoding="utf-8",
                )
                return {
                    "datasets": {
                        "secop_ii": {"counts": {"total": len(existing)}},
                        "secop_procesos": {"counts": {"total": 1}},
                    }
                }

            buf = io.StringIO()
            with (
                mock.patch.object(daily_mod.extract, "OUTPUT_DIR", target),
                mock.patch.object(daily_mod.extract, "main", side_effect=fake_extract_main),
                mock.patch.object(daily_mod.subprocess, "check_output", side_effect=fake_benford),
                mock.patch.object(daily_mod.incremental, "run_incremental", side_effect=fake_incremental),
                redirect_stdout(buf),
            ):
                daily_mod.daily()

            metrics = json.loads(buf.getvalue().strip())
            self.assertEqual(metrics["ledgerContracts"], 2)
            self.assertEqual(metrics["ledgerTenders"], 1)
            self.assertEqual(metrics["longitudinalEntities"], 2)

            self.assertTrue((target / "longitudinal_analytics.json").exists())
            self.assertTrue((target / "incremental_state.json").exists())
            self.assertTrue((target / "contracts_ledger.json").exists())
            manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
            self.assertIn("longitudinal_analytics.json", manifest["sha256"])
            self.assertIn("incremental_state.json", manifest["sha256"])
            self.assertIn("contracts_ledger.json", manifest["sha256"])

            longitudinal = json.loads((target / "longitudinal_analytics.json").read_text(encoding="utf-8"))
            self.assertEqual(longitudinal["entityValidation"]["totalRecords"], 2)
            self.assertEqual(longitudinal["entityValidation"]["uniqueEntities"], 2)

    def test_daily_leaves_target_untouched_when_longitudinal_fails(self):
        with TemporaryDirectory() as tmp:
            target = Path(tmp)
            original_manifest = {"generatedAt": "2026-12-31T00:00:00+00:00"}
            (target / "manifest.json").write_text(json.dumps(original_manifest), encoding="utf-8")

            def fake_extract_main():
                stage = daily_mod.extract.OUTPUT_DIR
                (stage / "entity_risk_summary.json").write_text(
                    json.dumps({"entities": {"Entidad A": {"contractCount": 1}}}),
                    encoding="utf-8",
                )
                (stage / "price_benchmarks.json").write_text(
                    json.dumps({"benchmarks": {"801116": {"count": 1}}}),
                    encoding="utf-8",
                )
                (stage / "tenders_latest.json").write_text(
                    json.dumps({"tenders": [{"ocid": "ocds-1"}]}),
                    encoding="utf-8",
                )
                return [1000000.0], 1, 1

            with (
                mock.patch.object(daily_mod.extract, "OUTPUT_DIR", target),
                mock.patch.object(daily_mod.extract, "main", side_effect=fake_extract_main),
                mock.patch.object(
                    daily_mod.subprocess,
                    "check_output",
                    return_value=json.dumps({"sample_size": 1, "excluded": 0}),
                ),
                mock.patch.object(
                    daily_mod.incremental,
                    "run_incremental",
                    return_value={
                        "datasets": {
                            "secop_ii": {"counts": {"total": 1}},
                            "secop_procesos": {"counts": {"total": 1}},
                        }
                    },
                ),
                mock.patch.object(
                    daily_mod.longitudinal_analytics,
                    "run_longitudinal_analytics",
                    side_effect=RuntimeError("boom"),
                ),
            ):
                with self.assertRaises(RuntimeError):
                    daily_mod.daily()

            self.assertEqual(
                json.loads((target / "manifest.json").read_text(encoding="utf-8")),
                original_manifest,
            )
            self.assertFalse((target / "longitudinal_analytics.json").exists())


if __name__ == "__main__":
    unittest.main()
