#!/usr/bin/env python3
"""
Controlled Staging Upload, Download Verification & Pointer Cutover (PLAN.md · Tras la revisión)

Implementa el cierre operativo hacia Hugging Face / Maloca sin doble escritura:
1. Verifica localmente los tres JSON obligatorios y sus SHA-256 contra `manifest.json`.
2. Comprueba la guardia de escritor único (`publisher_lock.json`) para evitar colisión
   con el publicador antiguo (`iberi22/VeedurIA` o tarea programada local).
3. Sube primero a un prefijo de ensayo inmutable (`staging/<run_id>/`).
4. Descarga los tres JSON desde el destino remoto y valida SHA-256 byte a byte.
5. Solo tras superar las tres descargas promueve el puntero `latest/` (o se detiene
   en staging si se ejecuta con `--stage-only`).
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

extract = importlib.import_module("extract-secop-to-datalake")

PUBLISHER_ID = "southwest-ai-labs/veeduria"
DEFAULT_REPO_ID = "iberi22/secop-datalake"
REQUIRED_ARTIFACTS = (
    ("tenders_latest.json", "tenders"),
    ("entity_risk_summary.json", "entities"),
    ("price_benchmarks.json", "benchmarks"),
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _atomic_write_json(path: Path, payload: Any) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True).encode("utf-8")
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return _sha256_bytes(data)


def verify_local_batch(data_dir: Path) -> dict[str, Any]:
    """Valida los tres JSON obligatorios y concilia sus SHA-256 contra manifest.json."""
    manifest_path = data_dir / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"Falta manifest.json en {data_dir}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest_hashes = manifest.get("sha256") if isinstance(manifest.get("sha256"), dict) else {}

    artifacts: dict[str, dict[str, Any]] = {}
    for filename, root_key in REQUIRED_ARTIFACTS:
        file_path = data_dir / filename
        if not file_path.exists():
            raise FileNotFoundError(f"Falta artefacto obligatorio: {filename}")
        raw_bytes = file_path.read_bytes()
        digest = _sha256_bytes(raw_bytes)
        expected = manifest_hashes.get(filename)
        if expected and expected != digest:
            raise ValueError(f"SHA-256 local no coincide con manifest.json para {filename}")

        payload = json.loads(raw_bytes.decode("utf-8"))
        collection = payload.get(root_key)
        if not isinstance(collection, (list, dict)) or len(collection) == 0:
            raise ValueError(f"Artefacto vacío o inválido: {filename} ({root_key})")

        artifacts[filename] = {
            "path": file_path,
            "rootKey": root_key,
            "count": len(collection),
            "sha256": digest,
            "sizeBytes": len(raw_bytes),
        }

    return {
        "manifest": manifest,
        "artifacts": artifacts,
    }


def build_hf_resolve_url(repo_id: str, remote_path: str, revision: str = "main") -> str:
    clean_path = remote_path.lstrip("/")
    return f"https://huggingface.co/datasets/{repo_id}/resolve/{revision}/{clean_path}"


def fetch_url_bytes(url: str, token: str = "") -> bytes:
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def check_single_writer_guard(
    repo_id: str,
    publisher_id: str = PUBLISHER_ID,
    force_takeover: bool = False,
    fetch_bytes: Callable[[str], bytes] | None = None,
) -> dict[str, Any]:
    """Verifica `latest/publisher_lock.json` para evitar doble escritura con el publicador antiguo."""
    lock_url = build_hf_resolve_url(repo_id, "latest/publisher_lock.json")
    fetcher = fetch_bytes or (lambda u: fetch_url_bytes(u))
    try:
        raw = fetcher(lock_url)
        lock = json.loads(raw.decode("utf-8"))
    except Exception:
        return {"lockFound": False, "activePublisher": None, "allowed": True}

    active = lock.get("activePublisher") if isinstance(lock, dict) else None
    if active and active != publisher_id and not force_takeover:
        raise RuntimeError(
            f"Escritor activo distinto detectado ({active}). "
            "Coordina la desactivación del publicador antiguo y usa --force-takeover para tomar control."
        )
    return {"lockFound": True, "activePublisher": active, "allowed": True}


def verify_remote_downloads(
    repo_id: str,
    staging_prefix: str,
    local_artifacts: dict[str, dict[str, Any]],
    fetch_bytes: Callable[[str], bytes] | None = None,
) -> dict[str, dict[str, Any]]:
    """Descarga los tres JSON desde staging y valida JSON + SHA-256 byte a byte."""
    fetcher = fetch_bytes or (lambda u: fetch_url_bytes(u))
    verified: dict[str, dict[str, Any]] = {}

    for filename, meta in local_artifacts.items():
        remote_path = f"{staging_prefix.rstrip('/')}/{filename}"
        url = build_hf_resolve_url(repo_id, remote_path)
        remote_bytes = fetcher(url)
        remote_sha = _sha256_bytes(remote_bytes)
        if remote_sha != meta["sha256"]:
            raise ValueError(
                f"SHA-256 remoto no coincide tras descarga para {filename}: "
                f"esperado={meta['sha256']} recibido={remote_sha}"
            )
        parsed = json.loads(remote_bytes.decode("utf-8"))
        collection = parsed.get(meta["rootKey"])
        if not isinstance(collection, (list, dict)) or len(collection) != meta["count"]:
            raise ValueError(f"Conteo remoto inconsistente tras descarga para {filename}")

        verified[filename] = {
            "url": url,
            "sha256": remote_sha,
            "count": len(collection),
            "verified": True,
        }

    return verified


def _hf_commit_files(
    repo_id: str,
    files_map: dict[str, bytes],
    commit_message: str,
    token: str,
) -> str:
    """Sube un lote atómico a Hugging Face Dataset usando huggingface_hub."""
    if not token:
        raise RuntimeError("Falta HF_STAGING_TOKEN o HF_TOKEN para publicar en Hugging Face.")
    from huggingface_hub import CommitOperationAdd, HfApi  # type: ignore

    api = HfApi(token=token)
    operations = [
        CommitOperationAdd(path_in_repo=remote_path, path_or_fileobj=payload)
        for remote_path, payload in sorted(files_map.items())
    ]
    info = api.create_commit(
        repo_id=repo_id,
        repo_type="dataset",
        operations=operations,
        commit_message=commit_message,
    )
    return str(getattr(info, "oid", "committed"))


def run_staging_cutover(
    data_dir: Path | None = None,
    repo_id: str = DEFAULT_REPO_ID,
    staging_prefix: str | None = None,
    promote: bool = False,
    dry_run: bool = False,
    force_takeover: bool = False,
    publisher_id: str = PUBLISHER_ID,
    token: str = "",
    commit_fn: Callable[[str, dict[str, bytes], str, str], str] | None = None,
    fetch_bytes: Callable[[str], bytes] | None = None,
) -> dict[str, Any]:
    """Ejecuta validación local -> staging -> verificación por descarga -> promoción opcional."""
    src_dir = (data_dir or extract.OUTPUT_DIR).resolve()
    now = datetime.now(timezone.utc)
    prefix = staging_prefix or f"staging/{now.strftime('%Y-%m-%d_%H%M%SZ')}"

    local = verify_local_batch(src_dir)
    artifacts = local["artifacts"]

    if dry_run:
        return {
            "mode": "dry_run",
            "repoId": repo_id,
            "stagingPrefix": prefix,
            "promoteRequested": promote,
            "localVerified": {k: v["sha256"] for k, v in artifacts.items()},
        }

    fetcher = fetch_bytes or (lambda u: fetch_url_bytes(u, token=token))
    committer = commit_fn or _hf_commit_files

    guard = check_single_writer_guard(
        repo_id=repo_id,
        publisher_id=publisher_id,
        force_takeover=force_takeover,
        fetch_bytes=fetcher,
    )

    staging_payloads: dict[str, bytes] = {}
    for filename, meta in artifacts.items():
        staging_payloads[f"{prefix}/{filename}"] = meta["path"].read_bytes()
    staging_payloads[f"{prefix}/manifest.json"] = (src_dir / "manifest.json").read_bytes()

    staging_commit = committer(
        repo_id,
        staging_payloads,
        f"chore(datalake): stage verified SECOP II batch {prefix}",
        token,
    )

    remote_verified = verify_remote_downloads(
        repo_id=repo_id,
        staging_prefix=prefix,
        local_artifacts=artifacts,
        fetch_bytes=fetcher,
    )

    promoted = False
    promote_commit: str | None = None
    if promote:
        lock_payload = {
            "activePublisher": publisher_id,
            "promotedAt": now.isoformat(),
            "promotedFrom": prefix,
            "sha256": {k: v["sha256"] for k, v in artifacts.items()},
        }
        latest_payloads: dict[str, bytes] = {
            f"latest/{filename}": meta["path"].read_bytes() for filename, meta in artifacts.items()
        }
        latest_payloads["latest/manifest.json"] = (src_dir / "manifest.json").read_bytes()
        latest_payloads["latest/publisher_lock.json"] = json.dumps(
            lock_payload, indent=2, ensure_ascii=False, sort_keys=True
        ).encode("utf-8")

        promote_commit = committer(
            repo_id,
            latest_payloads,
            f"chore(datalake): promote verified staging batch {prefix} to latest",
            token,
        )
        promoted = True

    receipt = {
        "ranAt": now.isoformat(),
        "repoId": repo_id,
        "publisherId": publisher_id,
        "stagingPrefix": prefix,
        "stagingCommit": staging_commit,
        "singleWriterGuard": guard,
        "remoteVerified": remote_verified,
        "promoted": promoted,
        "promoteCommit": promote_commit,
        "legacyDeactivationReminder": (
            "Desactiva la tarea programada local VeedurIA-Daily-SECOP-Datalake y el publicador "
            "antiguo en iberi22/VeedurIA para mantener un único escritor."
        ),
    }
    _atomic_write_json(src_dir / "cutover_receipt.json", receipt)
    return receipt


def main() -> None:
    parser = argparse.ArgumentParser(description="Publicación controlada con staging y verificación por descarga.")
    parser.add_argument("--data-dir", default=str(extract.OUTPUT_DIR))
    parser.add_argument("--repo-id", default=os.environ.get("HF_DATASET_REPO", DEFAULT_REPO_ID))
    parser.add_argument("--staging-prefix", default=None)
    parser.add_argument("--promote", action="store_true", help="Promueve latest/ solo tras verificar las 3 descargas.")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force-takeover", action="store_true")
    args = parser.parse_args()

    token = (os.environ.get("HF_STAGING_TOKEN") or os.environ.get("HF_TOKEN") or "").strip()
    result = run_staging_cutover(
        data_dir=Path(args.data_dir),
        repo_id=args.repo_id,
        staging_prefix=args.staging_prefix,
        promote=args.promote,
        dry_run=args.dry_run,
        force_takeover=args.force_takeover,
        token=token,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
