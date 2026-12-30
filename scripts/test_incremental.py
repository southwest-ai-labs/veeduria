import importlib
import json
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

inc = importlib.import_module("incremental")


def run_tests() -> None:
    now = datetime(2026, 12, 30, 12, 0, 0, tzinfo=timezone.utc)

    # 1. Ventana de solapamiento de 48h desde cursor previo
    win = inc.compute_window_start("2026-12-28T10:00:00", now=now, overlap_hours=48)
    assert win == "2026-12-26T10:00:00", f"Unexpected overlap window: {win}"

    # Sin cursor usa lookback inicial
    win_init = inc.compute_window_start(None, now=now, initial_lookback_days=7)
    assert win_init == "2026-12-23T12:00:00", f"Unexpected initial window: {win_init}"

    # 2. Paginación multi-página + repetición idempotente + corrección tardía
    calls: list[tuple[str, int]] = []

    def fake_fetch_run1(dataset_id: str, date_col: str, id_col: str, since_iso: str, limit: int, offset: int):
        calls.append((dataset_id, offset))
        if dataset_id == "jbjy-vk9h":
            if offset == 0:
                return [
                    {
                        "id_contrato": "C-001",
                        "nombre_entidad": "Alcaldia de Cali",
                        "objeto_del_contrato": "Servicios software",
                        "valor_del_contrato": "100000000",
                        "fecha_de_firma": "2026-12-27T09:00:00",
                        "modalidad_de_contratacion": "Seleccion abreviada",
                        "codigo_de_categoria_principal": "V1.81111500",
                    },
                    {
                        "id_contrato": "C-002",
                        "nombre_entidad": "Gobernacion del Valle",
                        "objeto_del_contrato": "Consultoria IA",
                        "valor_del_contrato": "250000000",
                        "fecha_de_firma": "2026-12-28T15:30:00",
                        "modalidad_de_contratacion": "Licitacion publica",
                        "codigo_de_categoria_principal": "V1.81112000",
                    },
                ]
            return []
        if dataset_id == "p6dx-8zbt":
            if offset == 0:
                return [
                    {
                        "id_del_proceso": "P-001",
                        "entidad": "MinTIC",
                        "nombre_del_procedimiento": "Plataforma datos abiertos",
                        "precio_base": "500000000",
                        "fecha_de_publicacion_del": "2026-12-28T08:00:00",
                        "fecha_de_recepcion_de": "2027-01-15T17:00:00",
                        "codigo_principal_de_categoria": "V1.81111500",
                    }
                ]
            return []
        return []

    def fake_fetch_run2_with_correction(
        dataset_id: str, date_col: str, id_col: str, since_iso: str, limit: int, offset: int
    ):
        assert since_iso == "2026-12-26T15:30:00" or since_iso == "2026-12-26T08:00:00"
        if dataset_id == "jbjy-vk9h":
            if offset == 0:
                return [
                    # Mismo C-001 idéntico -> unchanged
                    {
                        "id_contrato": "C-001",
                        "nombre_entidad": "Alcaldia de Cali",
                        "objeto_del_contrato": "Servicios software",
                        "valor_del_contrato": "100000000",
                        "fecha_de_firma": "2026-12-27T09:00:00",
                        "modalidad_de_contratacion": "Seleccion abreviada",
                        "codigo_de_categoria_principal": "V1.81111500",
                    },
                    # C-002 corregido tardíamente (valor actualizado) -> updated, sin duplicar
                    {
                        "id_contrato": "C-002",
                        "nombre_entidad": "Gobernacion del Valle",
                        "objeto_del_contrato": "Consultoria IA (adicion)",
                        "valor_del_contrato": "310000000",
                        "fecha_de_firma": "2026-12-28T15:30:00",
                        "modalidad_de_contratacion": "Licitacion publica",
                        "codigo_de_categoria_principal": "V1.81112000",
                    },
                ]
            return []
        if dataset_id == "p6dx-8zbt":
            return []
        return []

    with TemporaryDirectory() as tmp:
        out = Path(tmp)
        res1 = inc.run_incremental(
            output_dir=out,
            page_size=2,
            max_pages=5,
            fetch_page=fake_fetch_run1,
            now=now,
        )
        assert res1["datasets"]["secop_ii"]["counts"]["inserted"] == 2
        assert res1["datasets"]["secop_ii"]["counts"]["total"] == 2
        assert res1["datasets"]["secop_procesos"]["counts"]["inserted"] == 1
        assert ("jbjy-vk9h", 2) in calls, "Pagination should request second page after full first page"

        res2 = inc.run_incremental(
            output_dir=out,
            page_size=2,
            max_pages=5,
            fetch_page=fake_fetch_run2_with_correction,
            now=now,
        )
        c_counts = res2["datasets"]["secop_ii"]["counts"]
        assert c_counts["inserted"] == 0
        assert c_counts["updated"] == 1
        assert c_counts["unchanged"] == 1
        assert c_counts["total"] == 2

        ledger = json.loads((out / "contracts_ledger.json").read_text(encoding="utf-8"))
        assert ledger["C-002"]["valor"] == 310_000_000.0
        assert len(ledger) == 2

        state = json.loads((out / "incremental_state.json").read_text(encoding="utf-8"))
        assert state["cursors"]["secop_ii"] == "2026-12-28T15:30:00"
        assert state["cursors"]["secop_procesos"] == "2026-12-28T08:00:00"

    print("PASS: incremental.py verified (48h overlap, pagination, idempotent upsert, late correction)")


if __name__ == "__main__":
    run_tests()
