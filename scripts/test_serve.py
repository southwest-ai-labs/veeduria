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

    def request(self, path, payload=None, status=200):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            body = json.dumps(payload) if payload is not None else None
            conn.request("POST" if body else "GET", path, body)
            response = conn.getresponse()
            self.assertEqual(response.status, status)
            return json.loads(response.read() or b"null")
        finally:
            conn.close()

    def write(self, kind, records, stamp="2026-01-01T00:00:00Z"):
        (self.root / serve.FILES[kind]).write_text(json.dumps({
            "generatedAt": stamp, kind: records, "source": "PRIVATE", "count": 999
        }), encoding="utf8")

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

    def test_public_views_and_mcp(self):
        self.write("entities", {"PRIVATE": {"entityName": "PRIVATE", "contractCount": 2}})
        self.write("benchmarks", {"unspsc:123456": {"medianAmount": 10, "email": "PRIVATE"}})
        self.write("tenders", [{"ocid": "CO1.REQ.1", "title": "PRIVATE",
                                "rawMeta": "PRIVATE", "deadlineAt": "2026-02-03"}],
                   "2025-12-30T19:00:00-05:00")
        stats = self.request("/api/stats")
        self.assertEqual(stats, {"generatedAt": "2025-12-31T00:00:00+00:00",
                                 "entityCount": 1, "bucketCount": 1, "tenderCount": 1,
                                 "unavailable": []})

        def call(method, **params):
            return self.request("/api/mcp", {"jsonrpc": "2.0", "id": 0,
                                             "method": method, "params": params})

        self.assertIn("tools", call("initialize")["result"]["capabilities"])
        self.request("/api/mcp", {"jsonrpc": "2.0", "method": "notifications/initialized"}, 202)
        tools = call("tools/list")["result"]["tools"]
        self.assertEqual(tools, self.request("/api/mcp")["tools"])
        for tool in tools:
            name = tool["name"]
            response = call("tools/call", name=name, arguments={})
            self.assertEqual(response["id"], 0)
            self.assertNotIn("PRIVATE", json.dumps(response))
            self.assertEqual(json.loads(response["result"]["content"][0]["text"]),
                             self.request("/api/" + name))
        self.assertEqual(call("tools/call", name="entities", arguments={"q": "PRIVATE"})
                         ["error"]["code"], -32602)
        self.assertEqual(call("delete")["error"]["code"], -32601)


if __name__ == "__main__":
    unittest.main()
