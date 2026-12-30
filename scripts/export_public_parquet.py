#!/usr/bin/env python3
"""
Public Minimized Tables & Partitioned Parquet Exporter (PLAN.md · Semana 3)

Separa los ledgers históricos originales de las tablas públicas minimizadas:
- Allowlist estricta: excluye texto libre y posibles datos personales
  (`objeto`, `contratista`, `title`, `sourceUrl`, `rawMeta`).
- Concilia conteos de filas y totales en COP contra los JSON originales.
- Particiona por `source=<fuente>/date=<YYYY-MM-DD>/` (Parquet si Polars/PyArrow
  está disponible, más JSON minimizado y manifiesto SHA-256).
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

extract = importlib.import_module("extract-secop-to-datalake")

CONTRACT_EXCLUDED_FIELDS = ("objeto", "contratista")
TENDER_EXCLUDED_FIELDS = ("title", "sourceUrl", "rawMeta")


def _unspsc_prefixes(raw_codes: Any) -> list[str]:
    if not isinstance(raw_codes, list):
        return []
    seen: list[str] = []
    for code in raw_codes:
        prefix = str(code).strip().removeprefix("V1.")[:6]
        if len(prefix) >= 4 and prefix not in seen:
            seen.append(prefix)
    return seen


def minimize_contract(record: dict[str, Any]) -> dict[str, Any]:
    """Proyección pública minimizada de contrato (sin texto libre ni contratista)."""
    entity = str(record.get("entidad") or "Entidad Pública").strip()
    return {
        "id": str(record.get("id") or "").strip(),
        "entidadKey": extract.normalize_entity_key(entity),
        "entidad": entity,
        "nitEntidad": str(record.get("nitEntidad") or record.get("nit_entidad") or "").strip(),
        "codigoEntidad": str(record.get("codigoEntidad") or record.get("codigo_entidad") or "").strip(),
        "departamento": str(record.get("departamento") or "Colombia").strip(),
        "sector": str(record.get("sector") or "General").strip(),
        "modalidad": str(record.get("modalidad") or "").strip(),
        "valor": round(extract.parse_numeric(record.get("valor")), 2),
        "moneda": "COP",
        "fechaFirma": extract.normalize_iso_date(record.get("fechaFirma")) or "",
        "unspscPrefixes": _unspsc_prefixes(record.get("unspscCodes")),
        "nivelRiesgo": str(record.get("nivelRiesgo") or "Bajo"),
        "scoreRiesgo": round(extract.parse_numeric(record.get("scoreRiesgo")), 1),
    }


def minimize_tender(record: dict[str, Any]) -> dict[str, Any]:
    """Proyección pública minimizada de proceso (sin título libre, URL ni rawMeta)."""
    buyer = str(record.get("buyerName") or "Entidad Pública CO").strip()
    return {
        "ocid": str(record.get("ocid") or "").strip(),
        "sourcePortal": str(record.get("sourcePortal") or "SECOP_II").strip(),
        "jurisdiction": str(record.get("jurisdiction") or "CO").strip(),
        "buyerKey": extract.normalize_entity_key(buyer),
        "buyerName": buyer,
        "nitEntidad": str(record.get("nitEntidad") or record.get("nit_entidad") or "").strip(),
        "codigoEntidad": str(record.get("codigoEntidad") or record.get("codigo_entidad") or "").strip(),
        "modality": str(record.get("modality") or "").strip(),
        "budgetAmount": round(extract.parse_numeric(record.get("budgetAmount")), 2),
        "currency": "COP",
        "deadlineAt": extract.normalize_iso_date(record.get("deadlineAt")) or "",
        "unspscPrefixes": _unspsc_prefixes(record.get("classificationCodes")),
    }


def reconcile_totals(
    source_rows: list[dict[str, Any]],
    public_rows: list[dict[str, Any]],
    source_amount_key: str,
    public_amount_key: str,
) -> dict[str, Any]:
    """Contrasta conteo de registros y suma total COP entre fuente y tabla pública."""
    src_count = len(source_rows)
    pub_count = len(public_rows)
    if src_count != pub_count:
        raise ValueError(f"Conteo no conciliado: fuente={src_count} vs público={pub_count}")

    src_total = round(sum(extract.parse_numeric(r.get(source_amount_key)) for r in source_rows), 2)
    pub_total = round(sum(extract.parse_numeric(r.get(public_amount_key)) for r in public_rows), 2)
    diff = round(abs(src_total - pub_total), 2)
    if diff > 0.01:
        raise ValueError(f"Total COP no conciliado: fuente={src_total} vs público={pub_total} (diff={diff})")

    return {
        "rowCount": pub_count,
        "totalCop": pub_total,
        "diffCop": diff,
    }


def _atomic_write_bytes(path: Path, data: bytes) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return hashlib.sha256(data).hexdigest()


def _try_write_parquet(rows: list[dict[str, Any]], target_path: Path) -> bool:
    if not rows:
        return False
    try:
        import polars as pl  # type: ignore
    except ImportError:
        return False

    target_path.parent.mkdir(parents=True, exist_ok=True)
    df = pl.DataFrame(rows)
    tmp = target_path.with_suffix(".parquet.tmp")
    df.write_parquet(str(tmp))
    os.replace(tmp, target_path)
    return True


def _load_ledger_rows(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        return [v for v in raw.values() if isinstance(v, dict)]
    if isinstance(raw, list):
        return [v for v in raw if isinstance(v, dict)]
    raise ValueError(f"Formato inválido en ledger: {path}")


def export_public_partitions(
    input_dir: Path | None = None,
    output_dir: Path | None = None,
    date_utc: str | None = None,
    write_parquet: bool = True,
) -> dict[str, Any]:
    """Genera particiones públicas minimizadas y manifiesto reconciliado con SHA-256."""
    src_dir = (input_dir or extract.OUTPUT_DIR).resolve()
    dst_dir = (output_dir or (src_dir / "public")).resolve()
    day = date_utc or datetime.now(timezone.utc).strftime("%Y-%m-%d")

    datasets = [
        {
            "source": "secop_ii",
            "ledger": "contracts_ledger.json",
            "minimize": minimize_contract,
            "src_amount": "valor",
            "pub_amount": "valor",
            "excluded": list(CONTRACT_EXCLUDED_FIELDS),
        },
        {
            "source": "secop_procesos",
            "ledger": "tenders_ledger.json",
            "minimize": minimize_tender,
            "src_amount": "budgetAmount",
            "pub_amount": "budgetAmount",
            "excluded": list(TENDER_EXCLUDED_FIELDS),
        },
    ]

    partitions: dict[str, Any] = {}
    for cfg in datasets:
        ledger_path = src_dir / cfg["ledger"]
        if not ledger_path.exists():
            continue

        raw_rows = _load_ledger_rows(ledger_path)
        public_rows = [cfg["minimize"](r) for r in raw_rows]
        reconciliation = reconcile_totals(
            raw_rows,
            public_rows,
            source_amount_key=cfg["src_amount"],
            public_amount_key=cfg["pub_amount"],
        )

        part_dir = dst_dir / f"source={cfg['source']}" / f"date={day}"
        json_path = part_dir / "data.json"
        json_bytes = json.dumps(public_rows, indent=2, ensure_ascii=False, sort_keys=True).encode("utf-8")
        json_sha256 = _atomic_write_bytes(json_path, json_bytes)

        parquet_written = False
        parquet_sha256: str | None = None
        if write_parquet:
            pq_path = part_dir / "data.parquet"
            parquet_written = _try_write_parquet(public_rows, pq_path)
            if parquet_written and pq_path.exists():
                parquet_sha256 = hashlib.sha256(pq_path.read_bytes()).hexdigest()

        partitions[cfg["source"]] = {
            "partitionPath": f"source={cfg['source']}/date={day}",
            "reconciliation": reconciliation,
            "excludedFields": cfg["excluded"],
            "jsonFile": str(json_path.relative_to(dst_dir)).replace("\\", "/"),
            "jsonSha256": json_sha256,
            "parquetGenerated": parquet_written,
            "parquetSha256": parquet_sha256,
        }

    if not partitions:
        raise ValueError(f"No se encontraron ledgers incrementales en {src_dir}")

    manifest = {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "dateUtc": day,
        "privacyPolicy": "strict_allowlist_no_free_text_no_pii",
        "partitions": partitions,
    }
    manifest_path = dst_dir / "export_manifest.json"
    _atomic_write_bytes(manifest_path, json.dumps(manifest, indent=2, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Exporta tablas públicas minimizadas particionadas por fuente/fecha.")
    parser.add_argument("--input-dir", default=str(extract.OUTPUT_DIR))
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--date", default=None, help="Fecha UTC YYYY-MM-DD")
    parser.add_argument("--no-parquet", action="store_true")
    args = parser.parse_args()

    out = Path(args.output_dir) if args.output_dir else None
    manifest = export_public_partitions(
        input_dir=Path(args.input_dir),
        output_dir=out,
        date_utc=args.date,
        write_parquet=not args.no_parquet,
    )
    print(json.dumps(manifest, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
