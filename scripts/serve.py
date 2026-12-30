"""API ciudadana local. Ejecutar con python scripts/serve.py --port 8000."""
import argparse
import json
import math
import os
import re
from datetime import date, datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

FILES = {
    "tenders": "tenders_latest.json",
    "entities": "entity_risk_summary.json",
    "benchmarks": "price_benchmarks.json",
}
DESCRIPTIONS = {
    "stats": "Fecha y cobertura de la muestra SECOP II.",
    "tenders": "Procesos SECOP II con presupuesto COP y plazo conocido o nulo.",
    "entities": "Indicadores anónimos por entidad. El riesgo no demuestra irregularidades.",
    "benchmarks": "Distribuciones de montos contractuales en COP por categoría.",
}
TOOLS = [
    {"name": name, "description": description,
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}}
    for name, description in DESCRIPTIONS.items()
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
            "budgetAmount": number(row.get("budgetAmount")), "deadlineAt": deadline,
        }
    if kind == "entities":
        fields = ("contractCount", "totalValue", "avgRiskScore",
                  "directContractingRatio", "highRiskCount")
        return {field: number(row.get(field)) for field in fields}
    fields = ("sampleCount", "minAmount", "p25Amount", "medianAmount", "p75Amount", "maxAmount")
    return {"bucket": key if re.fullmatch(r"unspsc:[0-9]{4,6}", key) else None,
            **{field: number(row.get(field)) for field in fields}}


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
    return {"available": True, "generatedAt": generated.isoformat() if generated else None,
            kind: records}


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


def rpc(root, request):
    def error(code, message):
        return {"jsonrpc": "2.0", "id": ident, "error": {"code": code, "message": message}}

    ident = None
    if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
        return error(-32600, "Invalid Request")
    if "id" not in request:
        return None
    ident = request["id"]
    method = request["method"]
    params = request.get("params", {})
    if not isinstance(params, dict):
        return error(-32602, "Invalid params")
    if method == "initialize":
        result = {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}},
                  "serverInfo": {"name": "veeduria", "version": "1.0.0"}}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        name = params.get("name")
        if not isinstance(name, str) or name not in DESCRIPTIONS or params.get("arguments", {}) != {}:
            return error(-32602, "Invalid params")
        result = {"content": [{"type": "text", "text": json.dumps(query(root, name))}]}
    else:
        return error(-32601, "Method not found")
    return {"jsonrpc": "2.0", "id": ident, "result": result}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # No registrar rutas ni argumentos del cliente.

    def reply(self, status, data=None):
        body = b"" if data is None else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/mcp":
            return self.reply(200, {"endpoint": "/api/mcp", "method": "POST", "tools": TOOLS})
        if self.path in {"/api/" + name for name in DESCRIPTIONS}:
            return self.reply(200, query(self.server.root, self.path[5:]))
        self.reply(404, {"error": "Ruta desconocida"})

    def do_POST(self):
        if self.path not in ("/api/mcp", "/mcp"):
            return self.reply(404, {"error": "Ruta desconocida"})
        if self.headers.get("Origin"):
            return self.reply(403, {"error": "Origen no permitido"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 65536:
                return self.reply(413, {"error": "Tamaño inválido"})
            request = json.loads(self.rfile.read(size))
        except (ValueError, RecursionError):
            return self.reply(400, {"jsonrpc": "2.0", "id": None,
                                    "error": {"code": -32700, "message": "Parse error"}})
        response = rpc(self.server.root, request)
        self.reply(202 if response is None else 200, response)


def make_server(root, port=0):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.root = Path(root)
    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--data-dir", default=os.getenv("DATALAKE_OUTPUT_DIR") or
                        Path(__file__).resolve().parents[1] / "data" / "datalake")
    args = parser.parse_args()
    with make_server(args.data_dir, args.port) as server:
        print(f"http://127.0.0.1:{server.server_port}/api/stats", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
