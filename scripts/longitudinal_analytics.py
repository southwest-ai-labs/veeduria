#!/usr/bin/env python3
"""
Longitudinal Analytics & Entity-ID Validation (PLAN.md · Semana 4)

Implementa:
1. Validación de nombres de entidades frente a identificadores estables
   (`nitEntidad`, `codigoEntidad`, con respaldo trazable `name_fallback`),
   detectando deriva de nombres (aliases) y colisiones de nombres entre IDs.
2. Segmentación longitudinal por modalidad canónica y prefijo UNSPSC (6 dígitos),
   con series mensuales (`YYYY-MM`) y percentiles COP (p25, mediana, p75, p90).
3. Guardia estricta de tamaño mínimo de muestra: omite comparaciones de grupos
   pequeños (`n < min_group_size`) registrándolos explícitamente en `omittedSmallGroups`.
4. Contraste determinístico de una muestra de contratos contra la API oficial de SECOP II.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import re
import unicodedata
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

extract = importlib.import_module("extract-secop-to-datalake")

DEFAULT_MIN_GROUP_SIZE = 15
DEFAULT_MIN_ENTITY_SEGMENT_SIZE = 3
DEFAULT_SAMPLE_SIZE = 5
AMOUNT_TOLERANCE_COP = 0.01


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def normalize_canonical_name(name: str) -> str:
    ascii_text = _strip_accents(name).lower()
    cleaned = re.sub(r"[^a-z0-9]+", " ", ascii_text).strip()
    return cleaned


def _digits_only(raw: Any) -> str:
    return re.sub(r"\D+", "", str(raw or ""))


def resolve_stable_entity_id(record: dict[str, Any]) -> tuple[str, str]:
    """Resuelve un identificador estable de entidad y su origen ('nit' | 'codigo_entidad' | 'name_fallback')."""
    raw_nit = record.get("nitEntidad") or record.get("nit_entidad") or ""
    nit_digits = _digits_only(raw_nit)
    if len(nit_digits) >= 7:
        return f"CO-NIT-{nit_digits}", "nit"

    raw_code = record.get("codigoEntidad") or record.get("codigo_entidad") or ""
    code_digits = _digits_only(raw_code)
    if len(code_digits) >= 4:
        return f"CO-SECOP-ENT-{code_digits}", "codigo_entidad"

    name = str(record.get("entidad") or record.get("buyerName") or "").strip()
    slug = normalize_canonical_name(name).replace(" ", "-") or "sin-entidad"
    return f"NAME:{slug}", "name_fallback"


def normalize_modality(raw: Any) -> str:
    """Agrupa variantes de modalidad de contratación en categorías comparables."""
    text = normalize_canonical_name(str(raw or ""))
    if not text:
        return "sin_modalidad"
    if "directa" in text:
        return "contratacion_directa"
    if "licitacion" in text:
        return "licitacion_publica"
    if "abreviada" in text or "subasta" in text or "menor cuantia" in text:
        return "seleccion_abreviada"
    if "minima cuantia" in text:
        return "minima_cuantia"
    if "concurso" in text and "merito" in text:
        return "concurso_meritos"
    if "regimen especial" in text:
        return "regimen_especial"
    return "otra"


def extract_primary_unspsc(record: dict[str, Any], prefix_len: int = 6) -> str:
    """Extrae el prefijo UNSPSC principal (6 dígitos por defecto) o 'SIN_UNSPSC'."""
    candidates = record.get("unspscPrefixes") or record.get("unspscCodes") or record.get("classificationCodes") or []
    if isinstance(candidates, str):
        candidates = extract.extract_unspsc_codes(candidates)
    if isinstance(candidates, list):
        for code in candidates:
            digits = _digits_only(str(code).removeprefix("V1."))
            if len(digits) >= 4:
                return digits[:prefix_len]
    return "SIN_UNSPSC"


def _extract_year_month(record: dict[str, Any]) -> str:
    raw_date = record.get("fechaFirma") or record.get("deadlineAt") or ""
    iso = extract.normalize_iso_date(raw_date)
    return iso[:7] if iso else "sin_fecha"


def _percentile(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 2)
    idx = (len(sorted_vals) - 1) * p
    low = int(idx)
    high = min(low + 1, len(sorted_vals) - 1)
    frac = idx - low
    return round(sorted_vals[low] + (sorted_vals[high] - sorted_vals[low]) * frac, 2)


def validate_entities(contracts: list[dict[str, Any]]) -> dict[str, Any]:
    """Valida nombres de entidades frente a identificadores estables, detectando aliases y colisiones."""
    by_id: dict[str, dict[str, Any]] = {}
    name_to_ids: dict[str, set[str]] = defaultdict(set)
    source_counts: Counter[str] = Counter()

    for rec in contracts:
        entity_id, id_source = resolve_stable_entity_id(rec)
        source_counts[id_source] += 1
        raw_name = str(rec.get("entidad") or rec.get("buyerName") or "Entidad Pública").strip()
        norm_name = normalize_canonical_name(raw_name)
        val = extract.parse_numeric(rec.get("valor") if "valor" in rec else rec.get("budgetAmount"))

        entry = by_id.setdefault(
            entity_id,
            {
                "entityId": entity_id,
                "idSource": id_source,
                "nameCounts": Counter(),
                "normalizedNames": set(),
                "contractCount": 0,
                "totalCop": 0.0,
            },
        )
        entry["nameCounts"][raw_name] += 1
        if norm_name:
            entry["normalizedNames"].add(norm_name)
            name_to_ids[norm_name].add(entity_id)
        entry["contractCount"] += 1
        entry["totalCop"] = round(entry["totalCop"] + val, 2)

    entities_out: dict[str, dict[str, Any]] = {}
    drift_entities: list[dict[str, Any]] = []

    for entity_id, info in sorted(by_id.items()):
        most_common_name = info["nameCounts"].most_common(1)[0][0]
        observed = sorted(info["nameCounts"].keys())
        has_drift = len(info["normalizedNames"]) > 1
        item = {
            "entityId": entity_id,
            "idSource": info["idSource"],
            "canonicalName": most_common_name,
            "observedNames": observed,
            "hasNameDrift": has_drift,
            "contractCount": info["contractCount"],
            "totalCop": info["totalCop"],
        }
        entities_out[entity_id] = item
        if has_drift:
            drift_entities.append(
                {
                    "entityId": entity_id,
                    "canonicalName": most_common_name,
                    "observedNames": observed,
                }
            )

    name_collisions = [
        {"normalizedName": norm_name, "entityIds": sorted(ids)}
        for norm_name, ids in sorted(name_to_ids.items())
        if len(ids) > 1
    ]

    total_records = len(contracts)
    stable_records = source_counts["nit"] + source_counts["codigo_entidad"]
    return {
        "totalRecords": total_records,
        "uniqueEntities": len(entities_out),
        "stableIdRecords": stable_records,
        "nameFallbackRecords": source_counts["name_fallback"],
        "stableIdCoverage": round(stable_records / total_records, 4) if total_records else 0.0,
        "idSources": dict(source_counts),
        "nameDriftCount": len(drift_entities),
        "nameDriftEntities": drift_entities,
        "nameCollisionCount": len(name_collisions),
        "nameCollisions": name_collisions,
        "entities": entities_out,
    }


def build_longitudinal_segments(
    contracts: list[dict[str, Any]],
    min_group_size: int = DEFAULT_MIN_GROUP_SIZE,
    min_entity_segment_size: int = DEFAULT_MIN_ENTITY_SEGMENT_SIZE,
    unspsc_prefix_len: int = 6,
) -> dict[str, Any]:
    """Segmenta por modalidad y UNSPSC, omitiendo comparaciones en grupos pequeños."""
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)

    for rec in contracts:
        val = extract.parse_numeric(rec.get("valor") if "valor" in rec else rec.get("budgetAmount"))
        if val <= 0:
            continue
        modality = normalize_modality(rec.get("modalidad") or rec.get("modality"))
        unspsc = extract_primary_unspsc(rec, prefix_len=unspsc_prefix_len)
        entity_id, _ = resolve_stable_entity_id(rec)
        grouped[(modality, unspsc)].append(
            {
                "entityId": entity_id,
                "valor": val,
                "period": _extract_year_month(rec),
            }
        )

    comparable_segments: dict[str, dict[str, Any]] = {}
    omitted_small_groups: list[dict[str, Any]] = []
    entity_comparisons: list[dict[str, Any]] = []

    for (modality, unspsc), items in sorted(grouped.items()):
        seg_key = f"{modality}|unspsc:{unspsc}"
        n = len(items)
        if n < min_group_size:
            omitted_small_groups.append(
                {
                    "segmentKey": seg_key,
                    "modality": modality,
                    "unspscPrefix": unspsc,
                    "sampleSize": n,
                    "minRequired": min_group_size,
                    "reason": "below_min_sample_size",
                }
            )
            continue

        amounts = sorted(x["valor"] for x in items)
        p25 = _percentile(amounts, 0.25)
        median = _percentile(amounts, 0.50)
        p75 = _percentile(amounts, 0.75)
        p90 = _percentile(amounts, 0.90)
        unique_entities = len({x["entityId"] for x in items})

        by_month: dict[str, list[float]] = defaultdict(list)
        by_entity: dict[str, list[float]] = defaultdict(list)
        for x in items:
            by_month[x["period"]].append(x["valor"])
            by_entity[x["entityId"]].append(x["valor"])

        monthly_series = []
        for period in sorted(by_month.keys()):
            p_vals = sorted(by_month[period])
            monthly_series.append(
                {
                    "period": period,
                    "count": len(p_vals),
                    "totalCop": round(sum(p_vals), 2),
                    "medianCop": _percentile(p_vals, 0.50),
                }
            )

        comparable_segments[seg_key] = {
            "segmentKey": seg_key,
            "modality": modality,
            "unspscPrefix": unspsc,
            "sampleSize": n,
            "uniqueEntities": unique_entities,
            "totalCop": round(sum(amounts), 2),
            "p25Cop": p25,
            "medianCop": median,
            "p75Cop": p75,
            "p90Cop": p90,
            "iqrCop": round(p75 - p25, 2),
            "monthlySeries": monthly_series,
        }

        if median > 0:
            for entity_id, e_vals in sorted(by_entity.items()):
                if len(e_vals) < min_entity_segment_size:
                    continue
                e_sorted = sorted(e_vals)
                e_median = _percentile(e_sorted, 0.50)
                entity_comparisons.append(
                    {
                        "entityId": entity_id,
                        "segmentKey": seg_key,
                        "entitySampleSize": len(e_sorted),
                        "peerSampleSize": n,
                        "entityMedianCop": e_median,
                        "peerMedianCop": median,
                        "ratioToPeerMedian": round(e_median / median, 3),
                    }
                )

    return {
        "minGroupSize": min_group_size,
        "minEntitySegmentSize": min_entity_segment_size,
        "comparableSegmentCount": len(comparable_segments),
        "omittedSmallGroupCount": len(omitted_small_groups),
        "comparableSegments": comparable_segments,
        "omittedSmallGroups": omitted_small_groups,
        "entityComparisons": entity_comparisons,
    }


def fetch_secop_contract_by_id(contract_id: str) -> dict[str, Any] | None:
    """Consulta un contrato específico en SECOP II (jbjy-vk9h) por id_contrato o referencia_del_contrato."""
    safe_id = contract_id.replace("'", "''")
    where = f"id_contrato = '{safe_id}' OR referencia_del_contrato = '{safe_id}'"
    params = urllib.parse.urlencode({"$where": where, "$limit": "1"})
    url = f"https://www.datos.gov.co/resource/{extract.DATASETS['secop_ii']}.json?{params}"
    headers = {"Accept": "application/json"}
    token = extract.get_socrata_token()
    if token:
        headers["X-App-Token"] = token

    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=25) as resp:
        rows = json.load(resp)
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        return rows[0]
    return None


def select_deterministic_sample(
    contracts: list[dict[str, Any]],
    sample_size: int = DEFAULT_SAMPLE_SIZE,
) -> list[dict[str, Any]]:
    """Selecciona una muestra determinística espaciada uniformemente sobre los IDs ordenados."""
    with_ids = [c for c in contracts if str(c.get("id") or "").strip()]
    ordered = sorted(with_ids, key=lambda c: str(c.get("id")))
    if not ordered or sample_size <= 0:
        return []
    if len(ordered) <= sample_size:
        return ordered

    step = len(ordered) / sample_size
    return [ordered[int(i * step)] for i in range(sample_size)]


def verify_sample_against_secop(
    contracts: list[dict[str, Any]],
    sample_size: int = DEFAULT_SAMPLE_SIZE,
    fetch_by_id: Callable[[str], dict[str, Any] | None] = fetch_secop_contract_by_id,
) -> dict[str, Any]:
    """Contrasta una muestra determinística de contratos locales contra SECOP II."""
    sample = select_deterministic_sample(contracts, sample_size=sample_size)
    results: list[dict[str, Any]] = []
    matched = 0
    mismatched = 0
    missing = 0

    for local in sample:
        cid = str(local.get("id") or "").strip()
        remote_raw = fetch_by_id(cid)
        if not remote_raw:
            missing += 1
            results.append({"id": cid, "status": "missing_in_secop", "diffs": []})
            continue

        remote = extract.clean_contract(remote_raw)
        diffs: list[dict[str, Any]] = []

        local_val = round(extract.parse_numeric(local.get("valor")), 2)
        remote_val = round(extract.parse_numeric(remote.get("valor")), 2)
        if abs(local_val - remote_val) > AMOUNT_TOLERANCE_COP:
            diffs.append({"field": "valor", "local": local_val, "secop": remote_val})

        local_mod = normalize_modality(local.get("modalidad"))
        remote_mod = normalize_modality(remote.get("modalidad"))
        if local_mod != remote_mod:
            diffs.append({"field": "modalidad", "local": local_mod, "secop": remote_mod})

        local_date = extract.normalize_iso_date(local.get("fechaFirma")) or ""
        remote_date = extract.normalize_iso_date(remote.get("fechaFirma")) or ""
        if local_date and remote_date and local_date != remote_date:
            diffs.append({"field": "fechaFirma", "local": local_date, "secop": remote_date})

        local_eid, local_src = resolve_stable_entity_id(local)
        remote_eid, remote_src = resolve_stable_entity_id(remote)
        if local_src == remote_src and local_eid != remote_eid:
            diffs.append({"field": "entityId", "local": local_eid, "secop": remote_eid})

        if diffs:
            mismatched += 1
            results.append({"id": cid, "status": "mismatch", "diffs": diffs})
        else:
            matched += 1
            results.append({"id": cid, "status": "matched", "diffs": []})

    total = len(sample)
    return {
        "sampled": total,
        "matched": matched,
        "mismatched": mismatched,
        "missing": missing,
        "matchRate": round(matched / total, 4) if total else 0.0,
        "results": results,
    }


def _load_contracts(input_dir: Path) -> list[dict[str, Any]]:
    ledger = input_dir / "contracts_ledger.json"
    if ledger.exists():
        raw = json.loads(ledger.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return [v for v in raw.values() if isinstance(v, dict)]
        if isinstance(raw, list):
            return [v for v in raw if isinstance(v, dict)]
    raise FileNotFoundError(f"No se encontró contracts_ledger.json en {input_dir}")


def _atomic_write_json(path: Path, payload: Any) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True).encode("utf-8")
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return hashlib.sha256(data).hexdigest()


def run_longitudinal_analytics(
    input_dir: Path | None = None,
    output_path: Path | None = None,
    min_group_size: int = DEFAULT_MIN_GROUP_SIZE,
    min_entity_segment_size: int = DEFAULT_MIN_ENTITY_SEGMENT_SIZE,
    verify_secop: bool = False,
    sample_size: int = DEFAULT_SAMPLE_SIZE,
    fetch_by_id: Callable[[str], dict[str, Any] | None] = fetch_secop_contract_by_id,
) -> dict[str, Any]:
    """Ejecuta la analítica longitudinal completa y guarda el reporte atómicamente."""
    src_dir = (input_dir or extract.OUTPUT_DIR).resolve()
    out_file = (output_path or (src_dir / "longitudinal_analytics.json")).resolve()
    contracts = _load_contracts(src_dir)

    entity_validation = validate_entities(contracts)
    segmentation = build_longitudinal_segments(
        contracts,
        min_group_size=min_group_size,
        min_entity_segment_size=min_entity_segment_size,
    )
    sample_verification = (
        verify_sample_against_secop(contracts, sample_size=sample_size, fetch_by_id=fetch_by_id)
        if verify_secop
        else {"skipped": True, "reason": "verify_secop_disabled"}
    )

    report = {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "sourceDir": str(src_dir),
        "entityValidation": entity_validation,
        "segmentation": segmentation,
        "sampleVerification": sample_verification,
    }
    sha256 = _atomic_write_json(out_file, report)
    report["sha256"] = sha256
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Analítica longitudinal SECOP II (PLAN.md · Semana 4).")
    parser.add_argument("--input-dir", default=str(extract.OUTPUT_DIR))
    parser.add_argument("--output", default=None)
    parser.add_argument("--min-group-size", type=int, default=DEFAULT_MIN_GROUP_SIZE)
    parser.add_argument("--min-entity-segment-size", type=int, default=DEFAULT_MIN_ENTITY_SEGMENT_SIZE)
    parser.add_argument("--verify-secop", action="store_true")
    parser.add_argument("--sample-size", type=int, default=DEFAULT_SAMPLE_SIZE)
    args = parser.parse_args()

    out = Path(args.output) if args.output else None
    report = run_longitudinal_analytics(
        input_dir=Path(args.input_dir),
        output_path=out,
        min_group_size=args.min_group_size,
        min_entity_segment_size=args.min_entity_segment_size,
        verify_secop=args.verify_secop,
        sample_size=args.sample_size,
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
