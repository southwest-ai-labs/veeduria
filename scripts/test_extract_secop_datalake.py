import importlib.util
import os
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parent / "extract-secop-to-datalake.py"
spec = importlib.util.spec_from_file_location("extract_secop_to_datalake", SCRIPT_PATH)
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def run_tests() -> None:
    os.environ["SOCRATA_APP_TOKEN"] = "REDACTED"
    assert mod.get_socrata_token() == "", "REDACTED must never be sent as X-App-Token"

    os.environ["SOCRATA_APP_TOKEN"] = "tok_real_123"
    assert mod.get_socrata_token() == "tok_real_123"
    del os.environ["SOCRATA_APP_TOKEN"]
    assert mod.get_socrata_token() == ""

    tender = mod.normalize_tender_ocds(
        {
            "id_del_proceso": "CO1.REQ.9001001",
            "entidad": "Alcaldia de Cali",
            "nombre_del_procedimiento": "Plataforma analitica IA",
            "precio_base": "250000000",
            "codigo_principal_de_categoria": "V1.81111500",
            "modalidad_de_contratacion": "Seleccion Abreviada",
            "fecha_de_recepcion_de": "2026-12-31T17:00:00.000",
            "departamento_entidad": "Valle del Cauca",
        }
    )
    assert tender is not None
    assert tender["ocid"] == "CO1.REQ.9001001"
    assert tender["classificationCodes"] == ["81111500"]
    assert tender["deadlineAt"] == "2026-12-31"
    assert tender["budgetAmount"] == 250_000_000.0

    contract = mod.clean_contract(
        {
            "id_contrato": "CO1.PCCNTR.100",
            "nombre_entidad": "Alcaldia de Cali",
            "objeto_del_contrato": "Servicios de ingenieria de software e IA",
            "valor_del_contrato": "200000000",
            "modalidad_de_contratacion": "Contratacion directa",
            "codigo_de_categoria_principal": "V1.81111500",
            "tipo_de_contrato": "Prestacion de servicios",
        }
    )
    risk = mod.compute_entity_risk_summary([contract])
    assert risk["entityCount"] == 1
    assert "alcaldia de cali" in risk["entities"]
    assert risk["entities"]["alcaldia de cali"]["directContractingRatio"] == 1.0

    benchmarks = mod.compute_price_benchmarks([contract])
    assert "unspsc:811115" in benchmarks["benchmarks"]
    assert benchmarks["benchmarks"]["unspsc:811115"]["medianAmount"] == 200_000_000.0
    from tempfile import TemporaryDirectory
    from unittest.mock import patch
    import io
    import json

    assert mod.parse_numeric("$ 1.234,50") == 1234.5
    assert mod.parse_numeric("1,234.50") == 1234.5
    assert mod.parse_numeric("NaN") == 0
    with TemporaryDirectory() as tmp, patch.object(mod, "OUTPUT_DIR", Path(tmp)):
        previous = Path(tmp) / "tenders_latest.json"
        previous.write_text("previous")
        with patch.object(mod.urllib.request, "urlopen", return_value=io.BytesIO(b"[]")):
            try:
                mod.main()
            except ValueError:
                pass
            else:
                raise AssertionError("Empty dataset accepted")
        assert previous.read_text() == "previous"
        process = {"id_del_proceso":"P1", "nombre_del_procedimiento":"Obra", "precio_base":"9000000",
                   "fecha_de_ultima_publicaci":"2026-10-10", "codigo_principal_de_categoria":"81111500"}
        award = {"id_contrato":"C1", "nombre_entidad":"Entidad", "valor_del_contrato":"100000",
                 "codigo_de_categoria_principal":"81111500"}
        with patch.object(mod, "fetch_secop_batch", side_effect=[[award], [process]]):
            mod.main()
        assert json.loads(previous.read_text())["tenders"][0]["deadlineAt"] is None
        prices = json.loads((Path(tmp) / "price_benchmarks.json").read_text())
        assert prices["benchmarks"]["unspsc:811115"]["maxAmount"] == 100000
    print("PASS: extract-secop-to-datalake.py verified")


if __name__ == "__main__":
    run_tests()
