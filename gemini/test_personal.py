"""In-process Gemini registration, approval, token and revocation exercise."""
import base64
import copy
import hashlib
import os
import secrets
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs

from starlette.testclient import TestClient

from gemini.server import create_app

BASE = "https://groceries.example.org"
CALLBACK = "https://oauth-redirect.googleusercontent.com/r/test-grocery"


class Memory:
    def __init__(self, cipher):
        self.data = {}

    async def run(self, fn, write=False):
        data = copy.deepcopy(self.data)
        result = fn(data)
        if write:
            self.data = data
        return result


class PersonalFlow(unittest.TestCase):
    def test_link(self):
        owner = secrets.token_hex(32)
        with patch.dict(os.environ, MCP_ORIGIN=BASE, LINK_KEY_FILE="fake"), \
                patch("gemini.personal.State", Memory), patch("pathlib.Path.read_text", return_value=owner):
            app = create_app()
        http = self.enterContext(TestClient(app, base_url=BASE, follow_redirects=False))
        info = http.get("/.well-known/oauth-authorization-server").json()
        register = info["registration_endpoint"]
        metadata = {"redirect_uris": [CALLBACK], "grant_types": ["authorization_code", "refresh_token"],
                    "response_types": ["code"], "token_endpoint_auth_method": "client_secret_post"}
        self.assertEqual(http.post(register, json={**metadata, "redirect_uris": ["https://example.org"]}).status_code, 400)
        client = http.post(register, json=metadata).json()
        auth = {k: client[k] for k in ["client_id", "client_secret"]}
        verifier = secrets.token_urlsafe(40)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        start = http.get(info["authorization_endpoint"], params=dict(
            client_id=client["client_id"], response_type="code", redirect_uri=CALLBACK,
            state="test", code_challenge=challenge, code_challenge_method="S256", resource=BASE+"/mcp"))
        link = start.headers["location"]
        self.assertEqual(http.get(link).status_code, 200)
        self.assertEqual(http.post(link, data={"key": "wrong"}, headers={"Origin": BASE}).status_code, 403)
        self.assertEqual(http.post(link, data={"key": owner}).status_code, 403)
        reply = http.post(link, data={"key": owner}, headers={"Origin": BASE})
        target = reply.headers["location"]
        self.assertTrue(target.startswith(CALLBACK+"?"))
        params = parse_qs(urlsplit(target).query)
        self.assertEqual(params["state"], ["test"])
        grant = dict(**auth, grant_type="authorization_code", redirect_uri=CALLBACK,
                     code=params["code"][0], code_verifier=verifier)
        url = info["token_endpoint"]
        self.assertEqual(http.post(url, data={**grant, "code_verifier": "wrong"}).status_code, 400)
        tokens = http.post(url, data=grant).json()
        self.assertEqual(http.post(url, data=grant).status_code, 400)
        def check(token):
            return http.post("/mcp", headers={"Authorization": "Bearer "+token,
                             "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-11-25"},
                             json={"jsonrpc":"2.0", "id":1, "method":"tools/list"}).status_code
        self.assertEqual(check(tokens["access_token"]), 200)
        refresh = dict(**auth, grant_type="refresh_token", refresh_token=tokens["refresh_token"])
        renewed = http.post(url, data=refresh).json()
        self.assertEqual(check(renewed["access_token"]), 200)
        self.assertEqual(http.post(info["revocation_endpoint"], data=dict(**auth, token=renewed["refresh_token"])).status_code, 200)
        self.assertEqual(check(renewed["access_token"]), 401)
        self.assertEqual(http.post(url, data=refresh).status_code, 400)
