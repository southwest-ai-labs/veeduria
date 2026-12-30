#!/usr/bin/env python3
"""
SECOP II & Procesos Data Extractor -> Shared Hugging Face / Edge Data Lake
"""

from __future__ import annotations

import json
import math
import os
import re
import statistics
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = Path(os.environ.get("DATALAKE_OUTPUT_DIR", str(REPO_ROOT / "data" / "datalake")))

DATASETS = {
    "secop_ii": "jbjy-vk9h",
    "secop_integrado": "rpmr-utcd",
    "secop_procesos": "p6dx-8zbt",
}

UNSPSC_RE = re.compile(r"\b\d{6,8}\b")
ISO_DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")


def get_socrata_token() -> str:
    raw = (os.environ.get("SOCRATA_APP_TOKEN") or "").strip()
    if not raw or raw.upper() == "REDACTED":
        return ""
    return raw


def parse_numeric(val: Any) -> float:
    # SECOP uses decimal points. Accept unambiguous Colombian currency formats too.
    text = str(val).strip().removeprefix("$").strip()
    if re.fullmatch(r"(?:[0-9]{1,3}(?:[.][0-9]{3})+|[0-9]+),[0-9]{1,2}", text):
        text = text.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"[0-9]{1,3}(?:,[0-9]{3})+(?:[.][0-9]+)?", text):
        text = text.replace(",", "")
    try:
        amount = float(text)
    except ValueError:
        return 0.0
    return amount if math.isfinite(amount) and amount > 0 else 0.0


def extract_unspsc_codes(raw: Any) -> list[str]:
    if not isinstance(raw, str) or not raw.strip():
        return []
    seen: list[str] = []
    for match in UNSPSC_RE.findall(raw):
        if match not in seen:
            seen.append(match)
        if len(seen) >= 10:
            break
    return seen


def extract_secop_url(raw: Any) -> str:
    if isinstance(raw, str):
        return raw.strip()[:300]
    if isinstance(raw, dict):
        u = raw.get("url")
        if isinstance(u, str):
            return u.strip()[:300]
    return ""


def normalize_iso_date(raw: Any) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    m = ISO_DATE_RE.match(raw.strip())
    return m.group(1) if m else None


def normalize_entity_key(name: str) -> str:
    collapsed = re.sub(r"\s+", " ", (name or "").strip().lower())
    return collapsed


def fetch_secop_batch(dataset_id: str = "jbjy-vk9h", limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
    order = "fecha_de_publicacion_del DESC" if dataset_id == "p6dx-8zbt" else "fecha_de_firma DESC"
    url = (
        f"https://www.datos.gov.co/resource/{dataset_id}.json"
        f"?$limit={limit}&$offset={offset}&$order={urllib.parse.quote(order)}"
    )
    headers = {"Accept": "application/json"}
    token = get_socrata_token()
    if token:
        headers["X-App-Token"] = token

    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.load(resp)
    if not isinstance(data, list) or not data:
        raise ValueError(f"Invalid or empty SECOP response for {dataset_id}")
    return data


def clean_contract(raw: dict[str, Any]) -> dict[str, Any]:
    is_proceso = "id_del_proceso" in raw or "precio_base" in raw
    if is_proceso:
        contract_id = raw.get("id_del_proceso") or raw.get("referencia_del_proceso") or "N/A"
        entity = raw.get("entidad") or raw.get("nombre_entidad") or "Entidad Pública"
        obj = (
            raw.get("nombre_del_procedimiento")
            or raw.get("descripci_n_del_procedimiento")
            or raw.get("descripci_n_del_proceso")
            or "Sin descripción"
        )
        contractor = raw.get("nombre_del_proveedor") or raw.get("nombre_del_adjudicador") or "En proceso / No adjudicado"
        dept = raw.get("departamento_entidad") or raw.get("departamento") or "Colombia"
        val_str = raw.get("precio_base") or raw.get("valor_total_adjudicacion") or "0"
        fecha = (
            raw.get("fecha_de_publicacion_del")

            or ""
        )
        sector = raw.get("tipo_de_contrato") or raw.get("codigo_principal_de_categoria") or "General"
        modalidad = raw.get("modalidad_de_contratacion") or ""
        fase = raw.get("fase") or raw.get("estado_del_procedimiento") or ""
        unspsc_codes = extract_unspsc_codes(raw.get("codigo_principal_de_categoria"))
    else:
        contract_id = (
            raw.get("referencia_del_contrato")
            or raw.get("id_contrato")
            or raw.get("numero_del_contrato")
            or "N/A"
        )
        entity = raw.get("nombre_entidad") or raw.get("nombre_de_la_entidad") or "Entidad Pública"
        obj = (
            raw.get("objeto_del_contrato")
            or raw.get("objeto_a_contratar")
            or raw.get("descripcion_del_proceso")
            or "Sin descripción"
        )
        contractor = raw.get("proveedor_adjudicado") or raw.get("nom_raz_social_contratista") or "Sin Contratista Registrado"
        dept = raw.get("departamento") or raw.get("departamento_entidad") or "Colombia"
        val_str = raw.get("valor_del_contrato") or raw.get("valor_contrato") or "0"
        fecha = (
            raw.get("fecha_de_firma")
            or raw.get("fecha_de_firma_del_contrato")
            or ""
        )
        sector = raw.get("tipo_de_contrato") or "General"
        modalidad = raw.get("modalidad_de_contratacion") or raw.get("modalidad_de_contrataci_n") or ""
        fase = ""
        unspsc_codes = extract_unspsc_codes(raw.get("codigo_de_categoria_principal"))

    val = parse_numeric(val_str)

    risk_score = 15.0
    if val > 1_000_000_000:
        risk_score += 20.0
    if "directa" in str(modalidad).lower():
        risk_score += 35.0
    if "urgencia" in str(obj).lower() or "emergencia" in str(obj).lower():
        risk_score += 25.0
    if is_proceso:
        if raw.get("adjudicado") == "No" and str(modalidad).lower().startswith("contrataci"):
            risk_score += 10.0
        if str(raw.get("proveedores_invitados", "")) == "0" and "directa" in str(modalidad).lower():
            risk_score += 15.0
        if "presentaci" in str(fase).lower():
            risk_score += 5.0

    level = "Bajo"
    if risk_score > 75:
        level = "Critico"
    elif risk_score > 50:
        level = "Alto"
    elif risk_score > 30:
        level = "Medio"

    return {
        "id": str(contract_id),
        "entidad": str(entity),
        "nitEntidad": str(raw.get("nit_entidad") or "").strip(),
        "codigoEntidad": str(raw.get("codigo_entidad") or "").strip(),
        "objeto": str(obj),
        "valor": val,
        "moneda": "COP",
        "fechaFirma": str(fecha).split("T")[0] if "T" in str(fecha) else str(fecha),
        "contratista": str(contractor),
        "departamento": str(dept),
        "sector": str(sector),
        "modalidad": str(modalidad),
        "unspscCodes": unspsc_codes,
        "nivelRiesgo": level,
        "scoreRiesgo": round(risk_score, 1),
    }


def normalize_tender_ocds(raw: dict[str, Any]) -> dict[str, Any] | None:
    """Normaliza un proceso SECOP II (p6dx-8zbt) al contrato NormalizedTender."""
    ocid = str(raw.get("id_del_proceso") or raw.get("referencia_del_proceso") or "").strip()
    title = str(
        raw.get("nombre_del_procedimiento") or raw.get("descripci_n_del_procedimiento") or ""
    ).strip()
    if not ocid or not title:
        return None

    return {
        "ocid": ocid[:120],
        "sourcePortal": "SECOP_II",
        "jurisdiction": "CO",
        "buyerName": str(raw.get("entidad") or "Entidad Pública CO").strip()[:180],
        "nitEntidad": str(raw.get("nit_entidad") or "").strip(),
        "codigoEntidad": str(raw.get("codigo_entidad") or "").strip(),
        "title": title[:260],
        "modality": str(raw.get("modalidad_de_contratacion") or "Proceso SECOP II").strip()[:120],
        "budgetAmount": parse_numeric(raw.get("precio_base")),
        "currency": "COP",
        "deadlineAt": normalize_iso_date(
            raw.get("fecha_de_recepcion_de")
        ),
        "sourceUrl": extract_secop_url(raw.get("urlproceso")),
        "classificationCodes": extract_unspsc_codes(raw.get("codigo_principal_de_categoria")),
        "rawMeta": {
            "fase": raw.get("fase"),
            "departamento": raw.get("departamento_entidad"),
            "ciudad": raw.get("ciudad_entidad"),
            "estado": raw.get("estado_del_procedimiento"),
            "proveedoresInvitados": raw.get("proveedores_invitados"),
            "adjudicado": raw.get("adjudicado"),
        },
    }


def compute_entity_risk_summary(contracts: list[dict[str, Any]]) -> dict[str, Any]:
    grouped: dict[str, dict[str, Any]] = {}
    level_rank = {"Bajo": 1, "Medio": 2, "Alto": 3, "Critico": 4}

    for item in contracts:
        name = str(item.get("entidad") or "").strip()
        if not name:
            continue
        key = normalize_entity_key(name)
        entry = grouped.setdefault(
            key,
            {
                "entityName": name,
                "contractCount": 0,
                "totalValue": 0.0,
                "riskSum": 0.0,
                "maxRiskLevel": "Bajo",
                "directCount": 0,
                "highRiskCount": 0,
            },
        )
        entry["contractCount"] += 1
        entry["totalValue"] += parse_numeric(item.get("valor"))
        score = parse_numeric(item.get("scoreRiesgo"))
        entry["riskSum"] += score
        lvl = str(item.get("nivelRiesgo") or "Bajo")
        if level_rank.get(lvl, 1) > level_rank.get(entry["maxRiskLevel"], 1):
            entry["maxRiskLevel"] = lvl
        if "directa" in str(item.get("modalidad") or "").lower():
            entry["directCount"] += 1
        if lvl in ("Alto", "Critico"):
            entry["highRiskCount"] += 1

    entities: dict[str, dict[str, Any]] = {}
    for key, entry in grouped.items():
        count = max(1, entry["contractCount"])
        entities[key] = {
            "entityName": entry["entityName"],
            "contractCount": entry["contractCount"],
            "totalValue": round(entry["totalValue"], 2),
            "avgRiskScore": round(entry["riskSum"] / count, 1),
            "maxRiskLevel": entry["maxRiskLevel"],
            "directContractingRatio": round(entry["directCount"] / count, 3),
            "highRiskCount": entry["highRiskCount"],
        }

    return {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "source": "SECOP_II:jbjy-vk9h",
        "entityCount": len(entities),
        "entities": entities,
    }


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    idx = (len(sorted_vals) - 1) * pct
    low = int(idx)
    high = min(len(sorted_vals) - 1, low + 1)
    frac = idx - low
    return sorted_vals[low] + (sorted_vals[high] - sorted_vals[low]) * frac


def compute_price_benchmarks(contracts: list[dict[str, Any]]) -> dict[str, Any]:
    buckets: dict[str, list[float]] = {}
    for item in contracts:
        val = parse_numeric(item.get("valor"))
        if val <= 0:
            continue
        codes = item.get("unspscCodes") or []
        if isinstance(codes, list) and codes:
            for code in codes:
                prefix = str(code).strip()[:6]
                if len(prefix) >= 4:
                    buckets.setdefault(f"unspsc:{prefix}", []).append(val)
        sector = str(item.get("sector") or "").strip().lower()
        if sector:
            buckets.setdefault(f"sector:{sector}", []).append(val)

    benchmarks: dict[str, dict[str, Any]] = {}
    for key, values in buckets.items():
        sorted_vals = sorted(values)
        benchmarks[key] = {
            "sampleCount": len(sorted_vals),
            "minAmount": round(sorted_vals[0], 2),
            "p25Amount": round(_percentile(sorted_vals, 0.25), 2),
            "medianAmount": round(statistics.median(sorted_vals), 2),
            "p75Amount": round(_percentile(sorted_vals, 0.75), 2),
            "maxAmount": round(sorted_vals[-1], 2),
            "currency": "COP",
        }

    return {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "source": "SECOP_II:jbjy-vk9h",
        "bucketCount": len(benchmarks),
        "benchmarks": benchmarks,
    }


def main() -> tuple[list[float], int, int]:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    token = get_socrata_token()
    contracts_limit = max(10, min(1000, int(os.environ.get("SECOP_CONTRACTS_LIMIT", "200"))))
    tenders_limit = max(10, min(1000, int(os.environ.get("SECOP_TENDERS_LIMIT", "120"))))

    print("🚀 Starting SECOP II Shared Extraction Pipeline (VeedurIA)...")
    print(f"🔑 Socrata App Token: {'configured' if token else 'anonymous (no X-App-Token header)'}")

    raw_contracts = fetch_secop_batch(DATASETS["secop_ii"], limit=contracts_limit)
    raw_tenders = fetch_secop_batch(DATASETS["secop_procesos"], limit=tenders_limit)

    unique = {c["id_contrato"]: c for c in raw_contracts if c.get("id_contrato")}
    contracts = [clean_contract(unique[k]) for k in sorted(unique)]
    normalized_tenders = [t for t in (normalize_tender_ocds(r) for r in raw_tenders) if t is not None]

    normalized_tenders = list({t["ocid"]: t for t in normalized_tenders}.values())
    normalized_tenders.sort(key=lambda t: (t["deadlineAt"] or "9999", t["ocid"]))
    if not normalized_tenders or not contracts:
        raise ValueError("Missing usable SECOP records")

    tenders_payload = {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "source": "SECOP_II:p6dx-8zbt",
        "count": len(normalized_tenders),
        "tenders": normalized_tenders,
    }
    (OUTPUT_DIR / "tenders_latest.json").write_text(
        json.dumps(tenders_payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    entity_risk = compute_entity_risk_summary(contracts)
    (OUTPUT_DIR / "entity_risk_summary.json").write_text(
        json.dumps(entity_risk, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    price_benchmarks = compute_price_benchmarks(contracts)
    (OUTPUT_DIR / "price_benchmarks.json").write_text(
        json.dumps(price_benchmarks, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    print(f"SECOP II: {len(contracts)} contracts, {len(normalized_tenders)} processes")
    return [c["valor"] for c in contracts], len(raw_contracts), len(raw_tenders)


if __name__ == "__main__":
    main()
