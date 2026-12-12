"""Exercise the HTTP boundary without an OAuth tenant or external Kroger calls."""
import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key
from starlette.testclient import TestClient

from gemini import server

BASE = "https://grocery.example.org"
ISSUER = "https://identity.example.org/"
ENV = dict(MCP_ORIGIN=BASE, MCP_ISSUER=ISSUER, MCP_OWNER_SUB="owner", MCP_CLIENT_ID="gemini")


class ConnectedApp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = generate_private_key(65537, 2048)

    def setUp(self):
        with patch.dict(os.environ, ENV):
            app = server.create_app()
        self.http = self.enterContext(TestClient(app, base_url=BASE))
        self.enterContext(patch.object(jwt.PyJWKClient, "get_signing_keys",
                                       return_value=[SimpleNamespace(key_id="test", key=self.key.public_key())]))

    def token(self, **changes):
        now = int(time.time())
        claims = dict(iss=ISSUER, sub="owner", azp="gemini", scope="grocery:read",
                      aud=BASE + "/mcp", iat=now, exp=now + 120)
        return jwt.encode({**claims, **changes}, self.key, algorithm="RS256", headers={"kid": "test"})

    def rpc(self, method="tools/list", params=None, token=None, version="2026-07-28"):
        headers = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": version,
                   "Authorization": "Bearer " + (token or self.token())}
        params = dict(params or {})
        if version == "2026-07-28":
            headers["Mcp-Method"] = method
            if "name" in params:
                headers["Mcp-Name"] = params["name"]
            params["_meta"] = {"io.modelcontextprotocol/protocolVersion": version,
                               "io.modelcontextprotocol/clientCapabilities": {}}
        return self.http.post("/mcp", headers=headers, json={
            "jsonrpc": "2.0", "id": 1, "method": method, "params": params})

    def test_discovery_and_denial(self):
        challenge = self.http.post("/mcp")
        self.assertEqual(challenge.status_code, 401)
        path = "/.well-known/oauth-protected-resource/mcp"
        self.assertIn(BASE + path, challenge.headers["www-authenticate"])
        info = self.http.get(path).json()
        self.assertEqual(info["resource"], BASE + "/mcp")
        self.assertEqual(info["authorization_servers"], [ISSUER])
        self.assertIn("grocery:read", info["scopes_supported"])
        for claims in [dict(sub="other"), dict(aud="wrong"), dict(exp=1), dict(azp="other"), dict(iss="wrong")]:
            self.assertEqual(self.rpc(token=self.token(**claims)).status_code, 401)
        self.assertEqual(self.rpc(token=self.token(scope="other")).status_code, 403)
        self.assertEqual(self.rpc(token="bad").status_code, 401)
        forged = jwt.encode({"sub": "owner"}, generate_private_key(65537, 2048),
                            algorithm="RS256", headers={"kid": "test"})
        self.assertEqual(self.rpc(token=forged).status_code, 401)

    def test_catalog(self):
        for version in ("2025-11-25", "2026-07-28"):
            reply = self.rpc(version=version)
            self.assertIn("result", reply.json(), reply.text)
            tools = reply.json()["result"]["tools"]
            self.assertEqual({t["name"] for t in tools}, {"find_kroger_stores", "search_kroger_products"})
            for tool in tools:
                self.assertTrue(tool["annotations"]["readOnlyHint"])
                self.assertFalse(tool["annotations"]["destructiveHint"])

    def call(self, name, **arguments):
        reply = self.rpc("tools/call", {"name": name, "arguments": arguments})
        self.assertIn("result", reply.json(), reply.text)
        return reply.json()["result"]

    @patch.object(server.kroger, "login", return_value="fake")
    def test_bounds_before_network(self, login):
        for location in ("91,2", "unknown"):
            self.assertTrue(self.call("find_kroger_stores", location=location)["isError"])
        for terms in ([], ["  "], ["milk"] * 16):
            self.assertTrue(self.call("search_kroger_products", store_id="01234567", queries=terms)["isError"])
        login.assert_not_called()

    @patch.dict(os.environ, KROGER_CLIENT_ID="test", KROGER_CLIENT_SECRET="test")
    @patch.object(server.kroger, "request")
    def test_shopping(self, send):
        send.side_effect = [{"access_token": "dummy"}, {"data": [{"locationId": "01234567"}]},
                            {"access_token": "dummy"}, {"data": [{"description": "Milk"}]}]
        result = self.call("find_kroger_stores", location="45202")
        self.assertIn("structuredContent", result, result)
        store = result["structuredContent"]["stores"][0]["locationId"]
        result = self.call("search_kroger_products", store_id=store, queries=["milk", "milk"])
        rows = result["structuredContent"]["results"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["matches"][0]["description"], "Milk")
        self.assertNotIn("dummy", str(result))
        self.assertEqual(send.call_count, 4)
