import base64
import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path

if __package__:
    from . import serve
else:
    import serve


class ServerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        server = serve.make_server(self.root)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(server.shutdown)
        self.port = server.server_port

    def request_raw(self, path, payload=None, status=200, headers=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            body = json.dumps(payload) if payload is not None else None
            req_headers = dict(headers or {})
            if body is not None:
                req_headers.setdefault("Content-Type", "application/json")
            conn.request("POST" if body is not None else "GET", path, body, req_headers)
            response = conn.getresponse()
            raw_body = response.read()
            self.assertEqual(response.status, status)
            return json.loads(raw_body or b"null"), dict(response.getheaders())
        finally:
            conn.close()

    def request(self, path, payload=None, status=200, headers=None):
        data, _ = self.request_raw(path, payload=payload, status=status, headers=headers)
        return data

    def write(self, kind, records, stamp="2026-01-01T00:00:00Z"):
        (self.root / serve.FILES[kind]).write_text(
            json.dumps({"generatedAt": stamp, kind: records, "source": "PRIVATE", "count": 999}),
            encoding="utf8",
        )

    def modern_call(self, method, params=None, headers=None, status=200, req_id=1):
        merged_params = dict(params or {})
        merged_params.setdefault(
            "_meta",
            {
                serve.VERSION_KEY: serve.MCP_MODERN_VERSION,
                serve.CLIENT_CAPABILITIES_KEY: {},
            },
        )
        req_headers = {
            "MCP-Protocol-Version": serve.MCP_MODERN_VERSION,
            "Mcp-Method": method,
        }
        if method == "tools/call" and "name" in merged_params:
            req_headers["Mcp-Name"] = merged_params["name"]
        if headers:
            req_headers.update(headers)
        return self.request_raw(
            "/api/mcp",
            {"jsonrpc": "2.0", "id": req_id, "method": method, "params": merged_params},
            status=status,
            headers=req_headers,
        )

    def test_missing_corrupt_and_invalid_date(self):
        (self.root / serve.FILES["entities"]).write_bytes(b"{")
        stats = self.request("/api/stats")
        self.assertIsNone(stats["generatedAt"])
        self.assertEqual(len(stats["unavailable"]), 3)
        self.assertEqual(stats["tenderCount"], 0)
        self.write("tenders", [{"deadlineAt": "invalid"}], "invalid")
        self.assertIsNone(self.request("/api/stats")["generatedAt"])
        self.assertIsNone(self.request("/api/tenders")["tenders"][0]["deadlineAt"])
        self.request("/api/tenders?q=PRIVATE", status=404)

    def test_public_views_and_legacy_mcp(self):
        self.write("entities", {"PRIVATE": {"entityName": "PRIVATE", "contractCount": 2}})
        self.write("benchmarks", {"unspsc:123456": {"medianAmount": 10, "email": "PRIVATE"}})
        self.write(
            "tenders",
            [{"ocid": "CO1.REQ.1", "title": "PRIVATE", "rawMeta": "PRIVATE", "deadlineAt": "2026-02-03"}],
            "2025-12-30T19:00:00-05:00",
        )
        stats = self.request("/api/stats")
        self.assertEqual(
            stats,
            {
                "generatedAt": "2025-12-31T00:00:00+00:00",
                "entityCount": 1,
                "bucketCount": 1,
                "tenderCount": 1,
                "unavailable": [],
            },
        )

        def call(method, **params):
            return self.request(
                "/api/mcp",
                {"jsonrpc": "2.0", "id": 0, "method": method, "params": params},
            )

        init_res = call("initialize")["result"]
        self.assertIn("tools", init_res["capabilities"])
        self.assertEqual(init_res["protocolVersion"], serve.MCP_LEGACY_VERSIONS[0])
        self.request("/api/mcp", {"jsonrpc": "2.0", "method": "notifications/initialized"}, 202)
        tools = call("tools/list")["result"]["tools"]
        meta_doc, meta_headers = self.request_raw("/api/mcp")
        self.assertEqual(meta_doc["protocolVersion"], serve.MCP_MODERN_VERSION)
        self.assertEqual(meta_headers.get("MCP-Protocol-Version"), serve.MCP_MODERN_VERSION)
        self.assertEqual(tools, meta_doc["tools"])
        for tool in tools:
            name = tool["name"]
            self.assertTrue(tool["annotations"]["readOnlyHint"])
            self.assertFalse(tool["annotations"]["destructiveHint"])
            response = call("tools/call", name=name, arguments={})
            self.assertEqual(response["id"], 0)
            self.assertNotIn("PRIVATE", json.dumps(response))
            self.assertEqual(
                json.loads(response["result"]["content"][0]["text"]),
                self.request("/api/" + name),
            )
        self.assertEqual(
            call("tools/call", name="entities", arguments={"q": "PRIVATE"})["error"]["code"],
            -32602,
        )
        self.assertEqual(call("delete")["error"]["code"], -32601)

    def test_modern_mcp_2026_07_28(self):
        self.write("entities", {"PRIVATE": {"entityName": "PRIVATE", "contractCount": 3}})
        self.write("benchmarks", {"unspsc:811115": {"medianAmount": 25}})
        self.write("tenders", [{"ocid": "CO1.REQ.9", "deadlineAt": "2026-05-01"}])

        # 1. server/discover con protocolo 2026-07-28
        disc, disc_headers = self.modern_call("server/discover")
        self.assertEqual(disc_headers.get("MCP-Protocol-Version"), "2026-07-28")
        self.assertEqual(disc["result"]["resultType"], "complete")
        self.assertIn("2026-07-28", disc["result"]["supportedVersions"])
        self.assertEqual(disc["result"]["cacheScope"], "public")
        self.assertEqual(disc["result"]["_meta"][serve.SERVER_INFO_KEY]["name"], "veeduria")

        # 2. tools/list moderno con envoltorio complete + ttlMs
        listed, list_headers = self.modern_call("tools/list")
        self.assertEqual(list_headers.get("MCP-Protocol-Version"), "2026-07-28")
        self.assertEqual(listed["result"]["resultType"], "complete")
        self.assertEqual(listed["result"]["ttlMs"], serve.MCP_DEFAULT_TOOLS_TTL_MS)
        self.assertEqual(
            [t["name"] for t in listed["result"]["tools"]],
            ["benchmarks", "entities", "stats", "tenders"],
        )

        # 3. tools/call moderno con cabecera RFC base64 y structuredContent
        encoded_name = "=?base64?" + base64.b64encode(b"stats").decode("ascii") + "?="
        called, _ = self.modern_call(
            "tools/call",
            params={"name": "stats", "arguments": {}},
            headers={"Mcp-Name": encoded_name},
        )
        self.assertEqual(called["result"]["resultType"], "complete")
        self.assertFalse(called["result"]["isError"])
        self.assertEqual(called["result"]["structuredContent"]["entityCount"], 1)

        # 4. ping
        ping_res, _ = self.modern_call("ping")
        self.assertEqual(ping_res["result"], {})

        # 5. Paridad cabecera/cuerpo (-32020) y versión no soportada (-32022)
        bad_method, _ = self.modern_call("tools/list", headers={"Mcp-Method": "ping"}, status=400)
        self.assertEqual(bad_method["error"]["code"], -32020)

        bad_ver, _ = self.modern_call(
            "server/discover",
            params={
                "_meta": {
                    serve.VERSION_KEY: "2099-01-01",
                    serve.CLIENT_CAPABILITIES_KEY: {},
                }
            },
            headers={"MCP-Protocol-Version": "2099-01-01"},
            status=400,
        )
        self.assertEqual(bad_ver["error"]["code"], -32022)
        self.assertIn("2026-07-28", bad_ver["error"]["data"]["supported"])

        # 6. Falta clientCapabilities en _meta (-32602)
        no_caps, _ = self.modern_call(
            "tools/list",
            params={"_meta": {serve.VERSION_KEY: "2026-07-28"}},
            status=400,
        )
        self.assertEqual(no_caps["error"]["code"], -32602)


if __name__ == "__main__":
    unittest.main()
