"""Single-owner OAuth for Gemini. The MCP SDK handles discovery, DCR and PKCE."""
import asyncio
import base64
import hashlib
import json
import os
import re
import secrets
import time
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from google.api_core.exceptions import NotFound, PreconditionFailed
from google.cloud import storage
from mcp.server.auth.provider import (
    AccessToken, AuthorizationCode, AuthorizeError, RefreshToken, RegistrationError,
    TokenError, construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.responses import HTMLResponse, RedirectResponse, Response

CALLBACK = re.compile(r"https://oauth-redirect\.googleusercontent\.com/[ra]/[a-zA-Z0-9._~-]+")
HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
           "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self' https://oauth-redirect.googleusercontent.com",
           "X-Content-Type-Options": "nosniff"}


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class State:
    """Small encrypted record with generation checks for single-use code exchange."""

    def __init__(self, cipher):
        self.bucket = storage.Client().bucket(os.environ["OAUTH_BUCKET"])
        self.cipher = cipher

    def transaction(self, operation, write):
        for _ in range(4):
            blob = self.bucket.blob("oauth.bin")
            try:
                raw = blob.download_as_bytes(timeout=8)
            except NotFound:
                records, generation = {}, 0
            else:
                records = json.loads(self.cipher.decrypt(raw))
                generation = int(blob.generation)
            records = {k: v for k, v in records.items() if v["until"] > time.time()}
            result = operation(records)
            if not write:
                return result
            try:
                blob.upload_from_string(self.cipher.encrypt(json.dumps(records).encode()),
                                        if_generation_match=generation, timeout=8)
                return result
            except PreconditionFailed:
                continue
        raise RuntimeError("Concurrent sign-in changes, retry the operation")

    async def run(self, operation, write=False):
        return await asyncio.to_thread(self.transaction, operation, write)


class Personal:
    def __init__(self, base, scope):
        self.base = base
        self.resource = base + "/mcp"
        self.scope = scope
        self.key = Path(os.environ["LINK_KEY_FILE"]).read_text().strip()
        if not re.fullmatch("[0-9A-Fa-f]{64}", self.key):
            raise ValueError("Invalid link key")
        self.cipher = Fernet(base64.urlsafe_b64encode(bytes.fromhex(self.key)))
        self.state = State(self.cipher)

    async def register_client(self, client_info):
        if not client_info.redirect_uris or not all(CALLBACK.fullmatch(str(u)) for u in client_info.redirect_uris):
            raise RegistrationError("invalid_redirect_uri", "Only Google account linking callbacks are supported")

        def save(records):
            if len(records) >= 32:
                raise RegistrationError("invalid_client_metadata", "Registration limit reached")
            records[client_info.client_id] = dict(client=client_info.model_dump(mode="json"),
                                                  until=time.time() + 3600)
        await self.state.run(save, True)

    async def get_client(self, client_id):
        row = await self.state.run(lambda records: records.get(client_id))
        return OAuthClientInformationFull.model_validate(row["client"]) if row else None

    async def authorize(self, client, params):
        if params.resource and params.resource != self.resource:
            raise AuthorizeError("invalid_request", "Unexpected resource")
        if params.scopes and self.scope not in params.scopes:
            raise AuthorizeError("invalid_scope", "Grocery access required")
        data = dict(client_id=client.client_id, redirect_uri=str(params.redirect_uri),
                    redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
                    code_challenge=params.code_challenge, state=params.state)
        ticket = self.cipher.encrypt(json.dumps(data).encode()).decode()
        return self.base + "/link?ticket=" + ticket

    async def link(self, request):
        ticket = request.query_params.get("ticket", "")
        try:
            data = json.loads(self.cipher.decrypt(ticket.encode(), ttl=600))
        except InvalidToken:
            return Response("Restart linking from Gemini.", 400, headers=HEADERS)
        if request.method == "GET":
            return HTMLResponse("""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Connect Kroger Grocery</title><main><h1>Connect Kroger Grocery</h1>
<p>Allow Gemini to look up stores, shelf locations, prices and stock with this server.</p>
<p>Continue only if you just started linking from your Gemini account.</p>
<form method="post"><label>Personal linking key <input name="key" type="password"
required maxlength="64" autocomplete="off"></label><button>Allow read access</button></form>
<p>Use the grocery-link-key value from Secret Manager. Keep Kroger credentials private.</p></main></html>""",
                                headers=HEADERS)
        if request.headers.get("origin") != self.base:
            return Response(status_code=403)
        async with request.form(max_fields=2, max_files=0) as form:
            supplied = str(form.get("key", "")).strip()
        if not secrets.compare_digest(supplied.encode(), self.key.encode()):
            return Response("Incorrect linking key.", 403, headers=HEADERS)
        state = data.pop("state")
        code = secrets.token_urlsafe(32)

        def approve(records):
            row = records.get(data["client_id"])
            if not row or row.get("ticket") == digest(ticket):
                return False
            row.update(ticket=digest(ticket), pending=dict(**data, expires_at=time.time() + 180,
                                                          code=digest(code)))
            return True
        if not await self.state.run(approve, True):
            return Response("Restart linking from Gemini.", 400, headers=HEADERS)
        redirect = construct_redirect_uri(data["redirect_uri"], code=code, state=state)
        return RedirectResponse(redirect, 303, headers=HEADERS)

    async def load_authorization_code(self, client, authorization_code):
        pending = await self.state.run(lambda r: r.get(client.client_id, {}).get("pending"))
        if pending and pending["code"] == digest(authorization_code):
            return AuthorizationCode(**{**pending, "code": authorization_code},
                                     scopes=[self.scope], resource=self.resource, subject="owner")

    async def exchange_authorization_code(self, client, authorization_code):
        return await self.issue(client.client_id, code=authorization_code.code)

    async def issue(self, client_id, code=None, refresh=None):
        access = secrets.token_urlsafe(32)
        refresh_key = refresh or secrets.token_urlsafe(32)

        def update(records):
            row = records.get(client_id, {})
            if code:
                pending = row.pop("pending", {})
                if pending.get("code") != digest(code) or pending["expires_at"] <= time.time():
                    raise TokenError("invalid_grant", "Expired or used code")
            elif row.get("refresh") != digest(refresh):
                raise TokenError("invalid_grant", "Revoked grant")
            row.update(access=digest(access), expires=int(time.time()) + 3600,
                       refresh=digest(refresh_key), until=int(time.time()) + 90 * 86400)
        await self.state.run(update, True)
        return OAuthToken(access_token=access, refresh_token=refresh_key, expires_in=3600, scope=self.scope)

    async def load_refresh_token(self, client, refresh_token):
        row = await self.state.run(lambda r: r.get(client.client_id))
        if row and row.get("refresh") == digest(refresh_token):
            return RefreshToken(token=refresh_token, client_id=client.client_id, scopes=[self.scope],
                                expires_at=int(row["until"]), resource=self.resource, subject="owner")

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        return await self.issue(client.client_id, refresh=refresh_token.token)

    async def load_access_token(self, token):
        if not re.fullmatch("[A-Za-z0-9_-]{43}", token):
            return None
        hashed = digest(token)
        rows = await self.state.run(lambda r: r)
        for client_id, row in rows.items():
            if row.get("access") == hashed and row["expires"] > time.time():
                return AccessToken(token=token, client_id=client_id, scopes=[self.scope],
                                   expires_at=row["expires"], resource=self.resource, subject="owner")

    async def revoke_token(self, token):
        def revoke(records):
            row = records.get(token.client_id, {})
            if digest(token.token) in (row.get("refresh"), row.get("access")):
                for field in ("access", "refresh", "pending"):
                    row.pop(field, None)
                row["until"] = time.time() + 3600
        await self.state.run(revoke, True)
