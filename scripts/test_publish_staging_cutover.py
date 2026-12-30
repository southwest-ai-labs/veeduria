import hashlib
import importlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

pub = importlib.import_module("publish_staging_cutover")


def _write_valid_batch(root: Path) -> dict[str, str]:
    files = {
        "tenders_latest.json": {"generatedAt": "2026-12-30T11:20:00Z", "tenders": [{"ocid": "CO1.REQ.1"}]},
        "entity_risk_summary.json": {"generatedAt": "2026-12-30T11:20:00Z", "entities": {"cali": {"contractCount": 1}}},
        "price_benchmarks.json": {"generatedAt": "2026-12-30T11:20:00Z", "benchmarks": {"unspsc:811115": {"medianAmount": 100}}},
    }
    hashes = {}
    for name, payload in files.items():
        raw = json.dumps(payload, indent=2).encode("utf-8")
        (root / name).write_bytes(raw)
        hashes[name] = hashlib.sha256(raw).hexdigest()

    manifest = {
        "generatedAt": "2026-12-30T11:20:00Z",
        "counts": {"tenders": 1, "entities": 1, "benchmarks": 1},
        "sha256": hashes,
    }
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return hashes


def run_tests() -> None:
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        hashes = _write_valid_batch(root)

        # 1. Dry-run valida SHA-256 locales sin tocar red
        dry = pub.run_staging_cutover(data_dir=root, dry_run=True, promote=True)
        assert dry["mode"] == "dry_run"
        assert dry["localVerified"] == hashes

        # 2. Bloqueo de escritor único rechaza si existe otro publicador activo sin --force-takeover
        remote_store: dict[str, bytes] = {
            pub.build_hf_resolve_url("org/test-ds", "latest/publisher_lock.json"): json.dumps(
                {"activePublisher": "iberi22/VeedurIA"}
            ).encode("utf-8")
        }
        try:
            pub.run_staging_cutover(
                data_dir=root,
                repo_id="org/test-ds",
                promote=True,
                token="tok_min",
                fetch_bytes=lambda u: remote_store[u],
                commit_fn=lambda *_: "should-not-run",
            )
        except RuntimeError as exc:
            assert "iberi22/VeedurIA" in str(exc)
        else:
            raise AssertionError("Single-writer guard must block concurrent publisher")

        # 3. Si una descarga de staging llega corrupta, aborta ANTES de promover latest/
        commits_corrupt: list[dict[str, bytes]] = []

        def commit_corrupt(repo_id: str, files_map: dict[str, bytes], msg: str, token: str) -> str:
            commits_corrupt.append(files_map)
            for path, raw in files_map.items():
                url = pub.build_hf_resolve_url(repo_id, path)
                # Corrompe deliberadamente price_benchmarks.json al subirlo
                remote_store[url] = b'{"benchmarks": {"tampered": true}}' if path.endswith("price_benchmarks.json") else raw
            return "oid_stage_corrupt"

        try:
            pub.run_staging_cutover(
                data_dir=root,
                repo_id="org/test-ds",
                staging_prefix="staging/corrupt-run",
                promote=True,
                force_takeover=True,
                token="tok_min",
                commit_fn=commit_corrupt,
                fetch_bytes=lambda u: remote_store[u],
            )
        except ValueError as exc:
            assert "SHA-256 remoto" in str(exc)
        else:
            raise AssertionError("Corrupt staging download must abort promotion")
        assert len(commits_corrupt) == 1, "latest/ must never be promoted after corrupt staging download"

        # 4. Modo stage-only verifica descargas pero NO toca latest/
        clean_store: dict[str, bytes] = {}
        stage_commits: list[dict[str, bytes]] = []

        def commit_clean(repo_id: str, files_map: dict[str, bytes], msg: str, token: str) -> str:
            stage_commits.append(files_map)
            for path, raw in files_map.items():
                clean_store[pub.build_hf_resolve_url(repo_id, path)] = raw
            return f"oid_{len(stage_commits)}"

        staged = pub.run_staging_cutover(
            data_dir=root,
            repo_id="org/test-ds",
            staging_prefix="staging/trial-1",
            promote=False,
            token="tok_min",
            commit_fn=commit_clean,
            fetch_bytes=lambda u: clean_store[u],
        )
        assert staged["promoted"] is False
        assert staged["promoteCommit"] is None
        assert len(stage_commits) == 1
        assert all(v["verified"] for v in staged["remoteVerified"].values())

        # 5. Promoción completa tras verificación de las 3 descargas
        promoted = pub.run_staging_cutover(
            data_dir=root,
            repo_id="org/test-ds",
            staging_prefix="staging/prod-1",
            promote=True,
            token="tok_min",
            commit_fn=commit_clean,
            fetch_bytes=lambda u: clean_store[u],
        )
        assert promoted["promoted"] is True
        assert promoted["promoteCommit"] == "oid_3"
        assert (root / "cutover_receipt.json").exists()
        lock_url = pub.build_hf_resolve_url("org/test-ds", "latest/publisher_lock.json")
        lock_doc = json.loads(clean_store[lock_url].decode("utf-8"))
        assert lock_doc["activePublisher"] == pub.PUBLISHER_ID
        assert lock_doc["promotedFrom"] == "staging/prod-1"

        # 6. Detectar manipulación local contra manifest.json
        (root / "tenders_latest.json").write_text('{"tenders": [{"ocid": "TAMPERED"}]}', encoding="utf-8")
        try:
            pub.verify_local_batch(root)
        except ValueError as exc:
            assert "SHA-256 local" in str(exc)
        else:
            raise AssertionError("Tampered local file must fail manifest SHA-256 check")

    print("PASS: publish_staging_cutover.py verified (manifest SHA-256, single-writer, download check, atomic promote)")


if __name__ == "__main__":
    run_tests()
