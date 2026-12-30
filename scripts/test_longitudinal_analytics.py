import importlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

la = importlib.import_module("longitudinal_analytics")


def _make_contract(
    cid: str,
    entidad: str,
    valor: float,
    modalidad: str,
    unspsc: str,
    fecha: str,
    nit: str = "",
    codigo: str = "",
) -> dict:
    return {
        "id": cid,
        "entidad": entidad,
        "nitEntidad": nit,
        "codigoEntidad": codigo,
        "valor": valor,
        "moneda": "COP",
        "modalidad": modalidad,
        "unspscCodes": [unspsc],
        "fechaFirma": fecha,
    }


def run_tests() -> None:
    # 1. Validación de identificadores estables, deriva de nombres y colisiones
    entity_rows = [
        _make_contract("E-1", "Alcaldía de Cali", 100_000_000, "Licitación Pública", "81111500", "2026-10-01", nit="890.399.011-3"),
        _make_contract("E-2", "ALCALDIA DE SANTIAGO DE CALI", 120_000_000, "Licitación Pública", "81111500", "2026-11-01", nit="8903990113"),
        _make_contract("E-3", "Hospital Central", 80_000_000, "Contratación directa", "85121800", "2026-11-02", codigo="760010"),
        _make_contract("E-4", "Hospital Central", 90_000_000, "Contratación directa", "85121800", "2026-11-03", codigo="760020"),
        _make_contract("E-5", "Entidad Sin NIT", 50_000_000, "Mínima Cuantía", "43230000", "2026-11-04"),
    ]

    ev = la.validate_entities(entity_rows)
    assert ev["uniqueEntities"] == 4
    assert ev["stableIdRecords"] == 4
    assert ev["nameFallbackRecords"] == 1
    assert ev["stableIdCoverage"] == 0.8
    assert ev["nameDriftCount"] == 1
    assert ev["nameDriftEntities"][0]["entityId"] == "CO-NIT-8903990113"
    assert ev["nameCollisionCount"] == 1
    assert ev["nameCollisions"][0]["normalizedName"] == "hospital central"
    assert ev["nameCollisions"][0]["entityIds"] == ["CO-SECOP-ENT-760010", "CO-SECOP-ENT-760020"]

    # 2. Segmentación por modalidad + UNSPSC y guardia de tamaño mínimo de muestra
    seg_rows = []
    # Grupo grande (n=6 >= min_group_size=5): Contratación directa | 811115
    for i in range(6):
        nit = "8903990113" if i < 4 else "8001002001"
        ent = "Alcaldía de Cali" if i < 4 else "Gobernación del Valle"
        month = "2026-10" if i < 3 else "2026-11"
        seg_rows.append(
            _make_contract(
                f"BIG-{i}",
                ent,
                (i + 1) * 10_000_000.0,
                "Contratación directa",
                "81111500",
                f"{month}-0{i + 1}",
                nit=nit,
            )
        )
    # Grupo pequeño (n=2 < min_group_size=5): Licitación Pública | 432300
    for i in range(2):
        seg_rows.append(
            _make_contract(
                f"SMALL-{i}",
                "MinTIC",
                300_000_000.0,
                "Licitación Pública",
                "43230000",
                f"2026-12-0{i + 1}",
                nit="8999990531",
            )
        )

    seg = la.build_longitudinal_segments(seg_rows, min_group_size=5, min_entity_segment_size=3)
    assert seg["comparableSegmentCount"] == 1
    assert seg["omittedSmallGroupCount"] == 1
    assert "contratacion_directa|unspsc:811115" in seg["comparableSegments"]
    assert "licitacion_publica|unspsc:432300" not in seg["comparableSegments"]
    assert seg["omittedSmallGroups"][0]["segmentKey"] == "licitacion_publica|unspsc:432300"
    assert seg["omittedSmallGroups"][0]["reason"] == "below_min_sample_size"

    big_seg = seg["comparableSegments"]["contratacion_directa|unspsc:811115"]
    assert big_seg["sampleSize"] == 6
    assert big_seg["medianCop"] == 35_000_000.0
    assert [m["period"] for m in big_seg["monthlySeries"]] == ["2026-10", "2026-11"]

    # Solo la entidad con >=3 contratos entra en entityComparisons (la de n=2 se omite)
    assert len(seg["entityComparisons"]) == 1
    assert seg["entityComparisons"][0]["entityId"] == "CO-NIT-8903990113"
    assert seg["entityComparisons"][0]["entitySampleSize"] == 4

    # 3. Contraste determinístico de muestra contra SECOP (matched, mismatch, missing)
    mock_secop = {
        "BIG-0": {
            "id_contrato": "BIG-0",
            "nombre_entidad": "Alcaldía de Cali",
            "nit_entidad": "8903990113",
            "valor_del_contrato": "10000000",
            "modalidad_de_contratacion": "Contratación directa",
            "fecha_de_firma": "2026-10-01T00:00:00.000",
        },
        "BIG-2": {
            "id_contrato": "BIG-2",
            "nombre_entidad": "Alcaldía de Cali",
            "nit_entidad": "8903990113",
            "valor_del_contrato": "99999999",  # diferencia deliberada
            "modalidad_de_contratacion": "Contratación directa",
            "fecha_de_firma": "2026-10-03T00:00:00.000",
        },
        # BIG-4 ausente deliberadamente en SECOP
    }

    sample_check = la.verify_sample_against_secop(
        [seg_rows[0], seg_rows[2], seg_rows[4]],
        sample_size=3,
        fetch_by_id=lambda cid: mock_secop.get(cid),
    )
    assert sample_check["sampled"] == 3
    assert sample_check["matched"] == 1
    assert sample_check["mismatched"] == 1
    assert sample_check["missing"] == 1

    # 4. Ejecución completa end-to-end con escritura atómica
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        ledger = {c["id"]: c for c in seg_rows}
        (root / "contracts_ledger.json").write_text(json.dumps(ledger), encoding="utf-8")

        report = la.run_longitudinal_analytics(
            input_dir=root,
            min_group_size=5,
            min_entity_segment_size=3,
            verify_secop=True,
            sample_size=2,
            fetch_by_id=lambda cid: mock_secop.get(cid),
        )
        out_path = root / "longitudinal_analytics.json"
        assert out_path.exists()
        assert report["segmentation"]["comparableSegmentCount"] == 1
        assert report["segmentation"]["omittedSmallGroupCount"] == 1
        assert report["sampleVerification"]["sampled"] == 2
        assert len(report["sha256"]) == 64

    print("PASS: longitudinal_analytics.py verified (stable IDs, segments, small-group guard, SECOP sample)")


if __name__ == "__main__":
    run_tests()
