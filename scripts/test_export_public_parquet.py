import importlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

exp = importlib.import_module("export_public_parquet")


def run_tests() -> None:
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        contracts_ledger = {
            "C-001": {
                "id": "C-001",
                "entidad": "Alcaldía de Cali",
                "objeto": "TEXTO LIBRE PRIVADO QUE NO DEBE SALIR",
                "contratista": "PERSONA NATURAL PII",
                "valor": 150_000_000.0,
                "moneda": "COP",
                "fechaFirma": "2026-12-28T10:00:00",
                "departamento": "Valle del Cauca",
                "sector": "Servicios",
                "modalidad": "Selección Abreviada",
                "unspscCodes": ["81111500", "81111599"],
                "nivelRiesgo": "Bajo",
                "scoreRiesgo": 15.0,
            },
            "C-002": {
                "id": "C-002",
                "entidad": "MinTIC",
                "objeto": "OTRO TEXTO LIBRE",
                "contratista": "CONTRATISTA X",
                "valor": 250_000_000.5,
                "moneda": "COP",
                "fechaFirma": "2026-12-29",
                "departamento": "Bogotá D.C.",
                "sector": "Tecnología",
                "modalidad": "Licitación Pública",
                "unspscCodes": ["43230000"],
                "nivelRiesgo": "Medio",
                "scoreRiesgo": 35.0,
            },
        }
        tenders_ledger = {
            "P-001": {
                "ocid": "P-001",
                "sourcePortal": "SECOP_II",
                "jurisdiction": "CO",
                "buyerName": "Gobernación del Valle",
                "title": "TITULO LIBRE EXCLUIDO",
                "modality": "Licitación Pública",
                "budgetAmount": 400_000_000.0,
                "currency": "COP",
                "deadlineAt": "2027-01-15",
                "sourceUrl": "https://secop.example/secret-query",
                "classificationCodes": ["81112000"],
                "rawMeta": {"internalNote": "omit"},
            }
        }

        (root / "contracts_ledger.json").write_text(json.dumps(contracts_ledger), encoding="utf-8")
        (root / "tenders_ledger.json").write_text(json.dumps(tenders_ledger), encoding="utf-8")

        out_dir = root / "public"
        manifest = exp.export_public_partitions(
            input_dir=root,
            output_dir=out_dir,
            date_utc="2026-12-30",
            write_parquet=True,
        )

        assert manifest["dateUtc"] == "2026-12-30"
        assert manifest["privacyPolicy"] == "strict_allowlist_no_free_text_no_pii"

        c_part = manifest["partitions"]["secop_ii"]
        assert c_part["partitionPath"] == "source=secop_ii/date=2026-12-30"
        assert c_part["reconciliation"]["rowCount"] == 2
        assert c_part["reconciliation"]["totalCop"] == 400_000_000.5
        assert c_part["reconciliation"]["diffCop"] == 0.0

        c_rows = json.loads((out_dir / c_part["jsonFile"]).read_text(encoding="utf-8"))
        for row in c_rows:
            assert "objeto" not in row
            assert "contratista" not in row
            assert "unspscPrefixes" in row

        t_part = manifest["partitions"]["secop_procesos"]
        assert t_part["partitionPath"] == "source=secop_procesos/date=2026-12-30"
        assert t_part["reconciliation"]["rowCount"] == 1
        assert t_part["reconciliation"]["totalCop"] == 400_000_000.0

        t_rows = json.loads((out_dir / t_part["jsonFile"]).read_text(encoding="utf-8"))
        assert "title" not in t_rows[0]
        assert "sourceUrl" not in t_rows[0]
        assert "rawMeta" not in t_rows[0]
        assert t_rows[0]["unspscPrefixes"] == ["811120"]

        # Validación estricta de reconciliación (falla si el total COP no cuadra)
        try:
            exp.reconcile_totals(
                [{"valor": 100.0}],
                [{"valor": 90.0}],
                source_amount_key="valor",
                public_amount_key="valor",
            )
        except ValueError:
            pass
        else:
            raise AssertionError("reconcile_totals must reject mismatched COP totals")

    print("PASS: export_public_parquet.py verified (PII minimized, reconciled, partitioned)")


if __name__ == "__main__":
    run_tests()
