"""API ciudadana local y servidor MCP (protocolo 2026-07-28 con respaldo legacy).
Ejecutar con python scripts/serve.py --port 8000.
"""
import argparse
import base64
import json
import math
import os
import re
from datetime import date, datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MCP_MODERN_VERSION = "2026-07-28"
MCP_LEGACY_VERSIONS = ("2025-11-25", "2025-06-18")
MCP_SUPPORTED_VERSIONS = [MCP_MODERN_VERSION, *MCP_LEGACY_VERSIONS]
MCP_DEFAULT_TOOLS_TTL_MS = 5 * 60_000

META_PREFIX = "io.modelcontextprotocol/"
VERSION_KEY = f"{META_PREFIX}protocolVersion"
CLIENT_CAPABILITIES_KEY = f"{META_PREFIX}clientCapabilities"
SERVER_INFO_KEY = f"{META_PREFIX}serverInfo"

MCP_RPC_ERROR = {
    "parse": -32700,
    "invalidRequest": -32600,
    "notFound": -32601,
    "invalidParams": -32602,
    "headerMismatch": -32020,
    "unsupportedVersion": -32022,
}

SERVER_INFO = {"name": "veeduria", "version": "1.1.0"}
SERVER_INSTRUCTIONS = (
    "API ciudadana de solo lectura sobre muestras agregadas SECOP II sin PII ni texto libre. "
    "Los indicadores de riesgo no demuestran irregularidades."
)

FILES = {
    "tenders": "tenders_latest.json",
    "entities": "entity_risk_summary.json",
    "benchmarks": "price_benchmarks.json",
}
DESCRIPTIONS = {
    "benchmarks": "Distribuciones de montos contractuales en COP por categoría.",
    "entities": "Indicadores anónimos por entidad. El riesgo no demuestra irregularidades.",
    "stats": "Fecha y cobertura de la muestra SECOP II.",
    "tenders": "Procesos SECOP II con presupuesto COP y plazo conocido o nulo.",
}
TITLES = {
    "benchmarks": "Benchmarks de precios SECOP II",
    "entities": "Resumen de riesgo por entidad",
    "stats": "Estadísticas de cobertura SECOP II",
    "tenders": "Procesos públicos SECOP II",
}
TOOLS = [
    {
        "name": name,
        "title": TITLES[name],
        "description": DESCRIPTIONS[name],
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {
            "title": TITLES[name],
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    }
    for name in sorted(DESCRIPTIONS)
]


def number(value):
    if type(value) is int or (type(value) is float and math.isfinite(value)):
        return value
    return None


def project(kind, key, row):
    if kind == "tenders":
        code = row.get("ocid")
        deadline = row.get("deadlineAt")
        try:
            deadline = date.fromisoformat(deadline).isoformat()
        except (TypeError, ValueError):
            deadline = None
        return {
            "ocid": code if isinstance(code, str) and re.fullmatch(r"CO1\.REQ\.\d+", code) else None,
            "budgetAmount": number(row.get("budgetAmount")),
            "deadlineAt": deadline,
        }
    if kind == "entities":
        fields = (
            "contractCount",
            "totalValue",
            "avgRiskScore",
            "directContractingRatio",
            "highRiskCount",
        )
        return {field: number(row.get(field)) for field in fields}
    fields = ("sampleCount", "minAmount", "p25Amount", "medianAmount", "p75Amount", "maxAmount")
    return {
        "bucket": key if re.fullmatch(r"unspsc:[0-9]{4,6}", key) else None,
        **{field: number(row.get(field)) for field in fields},
    }


def read_sample(root, kind):
    try:
        data = json.loads((root / FILES[kind]).read_bytes())
        rows = data[kind]
        if not isinstance(rows, list if kind == "tenders" else dict):
            raise ValueError
        items = enumerate(rows) if isinstance(rows, list) else rows.items()
        records = [project(kind, k, v) for k, v in items if isinstance(v, dict)]
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return {"available": False, "generatedAt": None, kind: []}
    try:
        stamp = datetime.fromisoformat(data.get("generatedAt"))
        generated = stamp.astimezone(timezone.utc) if stamp.tzinfo else None
    except (ValueError, TypeError, OverflowError):
        generated = None
    return {
        "available": True,
        "generatedAt": generated.isoformat() if generated else None,
        kind: records,
    }


def query(root, name):
    if name != "stats":
        return read_sample(root, name)
    samples = {kind: read_sample(root, kind) for kind in FILES}
    dates = [s["generatedAt"] for s in samples.values() if s["available"]]
    return {
        "generatedAt": min(dates) if dates and all(dates) else None,
        "unavailable": [k for k, s in samples.items() if not s["available"]],
        "entityCount": len(samples["entities"]["entities"]),
        "bucketCount": len(samples["benchmarks"]["benchmarks"]),
        "tenderCount": len(samples["tenders"]["tenders"]),
    }


def _header(headers, name):
    if headers is None:
        return None
    if hasattr(headers, "get"):
        val = headers.get(name)
        if val is not None:
            return val
        lower = name.lower()
        for k, v in headers.items():
            if str(k).lower() == lower:
                return v
    return None


def decode_header_value(raw):
    if raw is None:
        return None
    match = re.fullmatch(r"=\?base64\?(.*)\?=", raw)
    if not match:
        return raw
    try:
        return base64.b64decode(match.group(1), validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None


def read_era(headers, request):
    """Negocia revisión MCP HTTP (2026-07-28 vs legacy) y valida paridad cabecera/cuerpo."""
    params = request.get("params") if isinstance(request.get("params"), dict) else {}
    meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
    declared = meta.get(VERSION_KEY)
    header = _header(headers, "MCP-Protocol-Version")
    legacy_header = header is None or header in MCP_LEGACY_VERSIONS

    if declared is None and legacy_header and request.get("method") != "server/discover":
        version = header if header in MCP_LEGACY_VERSIONS else MCP_LEGACY_VERSIONS[0]
        return {"era": "legacy", "version": version}

    def mismatch(message):
        return {
            "era": "error",
            "status": 400,
            "code": MCP_RPC_ERROR["headerMismatch"],
            "message": message,
        }

    if header is None:
        return mismatch("Falta la cabecera MCP-Protocol-Version.")
    if not isinstance(declared, str):
        return mismatch(f"Falta {VERSION_KEY} en params._meta.")
    if header != declared:
        return mismatch("MCP-Protocol-Version no coincide con params._meta.")
    if declared != MCP_MODERN_VERSION:
        return {
            "era": "error",
            "status": 400,
            "code": MCP_RPC_ERROR["unsupportedVersion"],
            "message": "Unsupported protocol version",
            "data": {"supported": MCP_SUPPORTED_VERSIONS, "requested": declared},
        }
    if decode_header_value(_header(headers, "Mcp-Method")) != request.get("method"):
        return mismatch("Mcp-Method no coincide con el método.")
    if request.get("method") == "tools/call":
        if decode_header_value(_header(headers, "Mcp-Name")) != params.get("name"):
            return mismatch("Mcp-Name no coincide con params.name.")
    if not isinstance(meta.get(CLIENT_CAPABILITIES_KEY), dict):
        return {
            "era": "error",
            "status": 400,
            "code": MCP_RPC_ERROR["invalidParams"],
            "message": f"Falta {CLIENT_CAPABILITIES_KEY} en params._meta.",
        }
    return {"era": "modern", "version": MCP_MODERN_VERSION}


def _rpc_error(ident, code, message, data=None):
    err = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": ident, "error": err}


def rpc(root, request, headers=None):
    """Procesa una petición JSON-RPC 2.0 MCP. Devuelve el dict JSON-RPC (o None en notificación)."""
    payload, _, _ = rpc_with_meta(root, request, headers=headers)
    return payload


def rpc_with_meta(root, request, headers=None):
    """Procesa JSON-RPC 2.0 MCP devolviendo (payload | None, http_status, negotiated_version)."""
    if (
        not isinstance(request, dict)
        or request.get("jsonrpc") != "2.0"
        or not isinstance(request.get("method"), str)
    ):
        return _rpc_error(None, MCP_RPC_ERROR["invalidRequest"], "Invalid Request"), 400, MCP_MODERN_VERSION

    if "id" not in request:
        return None, 202, MCP_MODERN_VERSION

    ident = request["id"]
    if ident is not None and not isinstance(ident, (str, int)) or isinstance(ident, bool):
        return _rpc_error(None, MCP_RPC_ERROR["invalidRequest"], "Invalid Request"), 400, MCP_MODERN_VERSION

    method = request["method"]
    params = request.get("params", {})
    if not isinstance(params, dict):
        return _rpc_error(ident, MCP_RPC_ERROR["invalidParams"], "Invalid params"), 200, MCP_MODERN_VERSION

    negotiated = read_era(headers, request)
    if negotiated["era"] == "error":
        return (
            _rpc_error(ident, negotiated["code"], negotiated["message"], negotiated.get("data")),
            negotiated["status"],
            MCP_MODERN_VERSION,
        )

    era = negotiated["era"]
    version = negotiated["version"]

    if method == "server/discover":
        result = {
            "resultType": "complete",
            "supportedVersions": MCP_SUPPORTED_VERSIONS,
            "capabilities": {"tools": {"listChanged": False}},
            "instructions": SERVER_INSTRUCTIONS,
            "ttlMs": MCP_DEFAULT_TOOLS_TTL_MS,
            "cacheScope": "public",
            "_meta": {SERVER_INFO_KEY: SERVER_INFO},
        }
    elif method == "initialize":
        result = {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        if era == "modern":
            result = {
                "resultType": "complete",
                "tools": TOOLS,
                "ttlMs": MCP_DEFAULT_TOOLS_TTL_MS,
                "cacheScope": "public",
            }
        else:
            result = {"tools": TOOLS}
    elif method == "tools/call":
        name = params.get("name")
        if not isinstance(name, str) or name not in DESCRIPTIONS or params.get("arguments", {}) != {}:
            return _rpc_error(ident, MCP_RPC_ERROR["invalidParams"], "Invalid params"), 200, version
        data = query(root, name)
        content = [{"type": "text", "text": json.dumps(data)}]
        if era == "modern":
            result = {
                "resultType": "complete",
                "content": content,
                "structuredContent": data,
                "isError": False,
            }
        else:
            result = {"content": content}
    else:
        return _rpc_error(ident, MCP_RPC_ERROR["notFound"], "Method not found"), 200, version

    return {"jsonrpc": "2.0", "id": ident, "result": result}, 200, version


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # No registrar rutas ni argumentos del cliente.

    def reply(self, status, data=None, mcp_version=None):
        body = b"" if data is None else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if mcp_version:
            self.send_header("MCP-Protocol-Version", mcp_version)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/api/mcp", "/mcp"):
            return self.reply(
                200,
                {
                    "endpoint": "/api/mcp",
                    "method": "POST",
                    "protocolVersion": MCP_MODERN_VERSION,
                    "supportedVersions": MCP_SUPPORTED_VERSIONS,
                    "tools": TOOLS,
                },
                mcp_version=MCP_MODERN_VERSION,
            )
        if self.path in {"/api/" + name for name in DESCRIPTIONS}:
            return self.reply(200, query(self.server.root, self.path[5:]))
        self.reply(404, {"error": "Ruta desconocida"})

    def do_POST(self):
        if self.path not in ("/api/mcp", "/mcp"):
            return self.reply(404, {"error": "Ruta desconocida"})
        if self.headers.get("Origin"):
            return self.reply(403, {"error": "Origen no permitido"}, mcp_version=MCP_MODERN_VERSION)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 65536:
                return self.reply(413, {"error": "Tamaño inválido"}, mcp_version=MCP_MODERN_VERSION)
            request = json.loads(self.rfile.read(size))
        except (ValueError, RecursionError):
            return self.reply(
                400,
                _rpc_error(None, MCP_RPC_ERROR["parse"], "Parse error"),
                mcp_version=MCP_MODERN_VERSION,
            )
        response, status, version = rpc_with_meta(self.server.root, request, headers=self.headers)
        self.reply(status, response, mcp_version=version)


def make_server(root, port=0):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.root = Path(root)
    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument(
        "--data-dir",
        default=os.getenv("DATALAKE_OUTPUT_DIR")
        or Path(__file__).resolve().parents[1] / "data" / "datalake",
    )
    args = parser.parse_args()
    with make_server(args.data_dir, args.port) as server:
        print(f"http://127.0.0.1:{server.server_port}/api/stats", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
