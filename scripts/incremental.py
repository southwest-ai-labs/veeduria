#!/usr/bin/env python3
"""
Incremental SECOP II Historical Extractor (PLAN.md · Semana 2)

Implementa:
- Paginación determinística por fecha e ID (`$order`, `$where`, `$limit`, `$offset`).
- Ventana de solapamiento de 48 horas sobre el último cursor para capturar correcciones tardías.
- Upsert idempotente por ID (`id_contrato` / `id_del_proceso`) sin duplicar registros históricos.
- Reemplazo atómico de ledger y estado (`incremental_state.json`) con hash SHA-256.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

extract = importlib.import_module("extract-secop-to-datalake")

DEFAULT_OVERLAP_HOURS = 48
DEFAULT_PAGE_SIZE = 200
DEFAULT_MAX_PAGES = 10

DATASET_CONFIG = {
    "secop_ii": {
        "dataset_id": extract.DATASETS["secop_ii"],
        "date_col": "fecha_de_firma",
        "id_col": "id_contrato",
        "ledger_file": "contracts_ledger.json",
    },
    "secop_procesos": {
        "dataset_id": extract.DATASETS["secop_procesos"],
        "date_col": "fecha_de_publicacion_del",
        "id_col": "id_del_proceso",
        "ledger_file": "tenders_ledger.json",
    },
}


def compute_window_start(
    last_cursor: str | None,
    now: datetime,
    overlap_hours: int = DEFAULT_OVERLAP_HOURS,
    initial_lookback_days: int = 7,
) -> str:
    """Calcula el inicio de ventana ISO (YYYY-MM-DDTHH:MM:SS) con solapamiento de 48h."""
    if last_cursor:
        cleaned = last_cursor.strip().replace("Z", "+00:00")
        try:
            cursor_dt = datetime.fromisoformat(cleaned)
            if cursor_dt.tzinfo is None:
                cursor_dt = cursor_dt.replace(tzinfo=timezone.utc)
            return (cursor_dt - timedelta(hours=overlap_hours)).strftime("%Y-%m-%dT%H:%M:%S")
        except ValueError:
            pass
    return (now - timedelta(days=initial_lookback_days)).strftime("%Y-%m-%dT%H:%M:%S")


def fetch_secop_page(
    dataset_id: str,
    date_col: str,
    id_col: str,
    since_iso: str,
    limit: int = DEFAULT_PAGE_SIZE,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Consulta una página ordenada por fecha e ID desde Socrata SODA."""
    safe_since = since_iso.replace("'", "''")
    where = f"{date_col} >= '{safe_since}'"
    order = f"{date_col} ASC, {id_col} ASC"
    params = urllib.parse.urlencode(
        {
            "$where": where,
            "$order": order,
            "$limit": str(limit),
            "$offset": str(offset),
        }
    )
    url = f"https://www.datos.gov.co/resource/{dataset_id}.json?{params}"
    headers = {"Accept": "application/json"}
    token = extract.get_socrata_token()
    if token:
        headers["X-App-Token"] = token

    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.load(resp)
    if not isinstance(data, list):
        raise ValueError(f"Respuesta inesperada de SECOP II para {dataset_id}")
    return data


def paginate_dataset(
    dataset_key: str,
    since_iso: str,
    page_size: int = DEFAULT_PAGE_SIZE,
    max_pages: int = DEFAULT_MAX_PAGES,
    fetch_page: Callable[..., list[dict[str, Any]]] = fetch_secop_page,
) -> list[dict[str, Any]]:
    """Pagina secuencialmente hasta recibir una página incompleta/vacía o llegar a max_pages."""
    cfg = DATASET_CONFIG[dataset_key]
    collected: list[dict[str, Any]] = []
    offset = 0

    for _ in range(max_pages):
        page = fetch_page(
            cfg["dataset_id"],
            cfg["date_col"],
            cfg["id_col"],
            since_iso,
            limit=page_size,
            offset=offset,
        )
        if not page:
            break
        collected.extend(page)
        if len(page) < page_size:
            break
        offset += page_size

    return collected


def upsert_records_by_id(
    existing: dict[str, dict[str, Any]],
    incoming: list[dict[str, Any]],
    id_key: str,
) -> tuple[dict[str, dict[str, Any]], dict[str, int]]:
    """Aplica upsert idempotente por ID. Actualiza si el registro existente cambió."""
    merged = dict(existing)
    inserted = 0
    updated = 0
    unchanged = 0
    skipped = 0

    for item in incoming:
        raw_id = item.get(id_key)
        rec_id = str(raw_id).strip() if raw_id is not None else ""
        if not rec_id:
            skipped += 1
            continue
        if rec_id not in merged:
            merged[rec_id] = item
            inserted += 1
        elif merged[rec_id] != item:
            merged[rec_id] = item
            updated += 1
        else:
            unchanged += 1

    return merged, {
        "inserted": inserted,
        "updated": updated,
        "unchanged": unchanged,
        "skipped": skipped,
        "total": len(merged),
    }


def _atomic_write_json(path: Path, payload: Any) -> str:
    data = json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True).encode("utf-8")
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_bytes(data)
    os.replace(tmp_path, path)
    return hashlib.sha256(data).hexdigest()


def _load_json_dict(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    return raw if isinstance(raw, dict) else {}


def _extract_max_date(records: list[dict[str, Any]], date_col: str, fallback: str | None) -> str | None:
    best = fallback
    for rec in records:
        val = rec.get(date_col)
        if isinstance(val, str) and val.strip():
            candidate = val.strip().split("Z")[0][:19]
            if best is None or candidate > best:
                best = candidate
    return best


def run_incremental(
    output_dir: Path | None = None,
    overlap_hours: int = DEFAULT_OVERLAP_HOURS,
    page_size: int = DEFAULT_PAGE_SIZE,
    max_pages: int = DEFAULT_MAX_PAGES,
    initial_lookback_days: int = 7,
    fetch_page: Callable[..., list[dict[str, Any]]] = fetch_secop_page,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Ejecuta un ciclo incremental completo sobre contratos y procesos SECOP II."""
    target = (output_dir or extract.OUTPUT_DIR).resolve()
    target.mkdir(parents=True, exist_ok=True)
    current_time = now or datetime.now(timezone.utc)

    state_path = target / "incremental_state.json"
    state = _load_json_dict(state_path)
    cursors: dict[str, str | None] = dict(state.get("cursors", {}))
    summary: dict[str, Any] = {
        "ranAt": current_time.isoformat(),
        "overlapHours": overlap_hours,
        "datasets": {},
    }

    for key, cfg in DATASET_CONFIG.items():
        ledger_path = target / cfg["ledger_file"]
        existing = _load_json_dict(ledger_path)
        last_cursor = cursors.get(key)
        since_iso = compute_window_start(
            last_cursor,
            now=current_time,
            overlap_hours=overlap_hours,
            initial_lookback_days=initial_lookback_days,
        )

        raw_rows = paginate_dataset(
            key,
            since_iso=since_iso,
            page_size=page_size,
            max_pages=max_pages,
            fetch_page=fetch_page,
        )

        if key == "secop_ii":
            indexed_incoming = [
                {**extract.clean_contract(row), "id": str(row[cfg["id_col"]]).strip()}
                for row in raw_rows
                if row.get(cfg["id_col"])
            ]
            id_key = "id"
        else:
            indexed_incoming = [
                t for t in (extract.normalize_tender_ocds(row) for row in raw_rows) if t is not None
            ]
            id_key = "ocid"

        merged, counts = upsert_records_by_id(existing, indexed_incoming, id_key=id_key)
        sha256 = _atomic_write_json(ledger_path, merged)
        next_cursor = _extract_max_date(raw_rows, cfg["date_col"], last_cursor)
        cursors[key] = next_cursor

        summary["datasets"][key] = {
            "windowStart": since_iso,
            "fetchedRows": len(raw_rows),
            "counts": counts,
            "nextCursor": next_cursor,
            "ledgerFile": cfg["ledger_file"],
            "sha256": sha256,
        }

    state_payload = {
        "updatedAt": current_time.isoformat(),
        "overlapHours": overlap_hours,
        "cursors": cursors,
        "lastRun": summary["datasets"],
    }
    _atomic_write_json(state_path, state_payload)
    return summary


if __name__ == "__main__":
    result = run_incremental()
    print(json.dumps(result, indent=2, ensure_ascii=False))
