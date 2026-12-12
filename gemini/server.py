"""Single-owner Gemini connected app. Run from the repository with uvicorn."""
import asyncio
import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Annotated
from urllib.parse import urlsplit

import jwt
from mcp.server import MCPServer
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/kroger-grocery/scripts"))
import kroger

READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True)
SCOPE = "grocery:read"


class Stores(BaseModel):
    stores: list[dict]


class Products(BaseModel):
    locationId: str
    results: list[dict]


def origin(name):
    value = os.environ[name].rstrip("/")
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+", value):
        raise ValueError(f"{name} must be an HTTPS origin without a path")
    return value


class OwnerVerifier:
    """Verify Auth0 API access tokens locally against the tenant's signing keys."""

    def __init__(self, issuer, audience):
        self.issuer = issuer
        self.audience = audience
        self.owner = os.environ["MCP_OWNER_SUB"].strip()
        self.client = os.environ["MCP_CLIENT_ID"].strip()
        if not self.owner or not self.client:
            raise ValueError("Set the OAuth owner and client")
        self.keys = jwt.PyJWKClient(issuer + ".well-known/jwks.json", timeout=5, lifespan=300)
        self.lock = asyncio.Lock()

    async def verify_token(self, token):
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") != "RS256" or not header.get("kid"):
                return None
            # Use the cached key set. Unknown IDs must not force a network fetch.
            async with self.lock:
                keys = await asyncio.to_thread(self.keys.get_signing_keys)
            key = next((k for k in keys if k.key_id == header["kid"]), None)
            if key is None:
                return None
            data = jwt.decode(token, key.key, algorithms=["RS256"], issuer=self.issuer,
                              audience=self.audience, options={"require": ["exp", "sub", "iat"]})
            if data["sub"] != self.owner or data.get("azp", data.get("client_id")) != self.client:
                return None
            return AccessToken(token=token, client_id=self.client, subject=self.owner,
                               expires_at=data["exp"], resource=self.audience,
                               scopes=data.get("scope", "").split())
        except (jwt.PyJWTError, ValueError, TypeError, OSError):
            return None


async def lookup(operation, *args):
    def run():
        return operation(*args, kroger.login())

    try:
        return await asyncio.to_thread(run)
    except kroger.LookupFailure as exc:
        raise ToolError(str(exc)) from None


def create_app():
    base = origin("MCP_ORIGIN")
    resource = base + "/mcp"
    issuer = origin("MCP_ISSUER") + "/"
    server = MCPServer(
        "Kroger Grocery",
        instructions=(
            "Find Kroger supermarkets and look up live groceries by store. Use one store for a trip. "
            "Prefer a supermarket over a fuel kiosk. Check product relevance, report stockLevel "
            "separately from inStore fulfillment, and group lists by aisle including unresolved items."
        ),
        auth=AuthSettings(issuer_url=issuer, resource_server_url=resource,
                          required_scopes=[SCOPE], validate_token_resource=True),
        token_verifier=OwnerVerifier(issuer, resource),
        log_level="WARNING",
    )

    @server.tool(annotations=READ)
    async def find_kroger_stores(
        location: Annotated[str, Field(max_length=48, description="US ZIP, Kroger location ID or latitude,longitude")],
        limit: Annotated[int, Field(ge=1, le=10)] = 5,
    ) -> Stores:
        """Find stores before product lookup. Use the name, street and department clues to disambiguate."""
        value = location.strip()
        args = SimpleNamespace(zip=None, id=None, coords=None, limit=limit)
        if re.fullmatch("[0-9]{5}", value):
            args.zip = value
        elif re.fullmatch("[0-9]{8}", value):
            args.id = value
        elif re.fullmatch(r"-?[0-9]{1,3}(?:\.[0-9]+)?,\s*-?[0-9]{1,3}(?:\.[0-9]+)?", value):
            lat, lon = map(float, value.split(","))
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ToolError("Coordinates outside valid range")
            args.coords = f"{lat},{lon}"
        else:
            raise ToolError("Use a five-digit ZIP, eight-digit location ID or latitude,longitude")
        return Stores(stores=await lookup(kroger.stores, args))

    @server.tool(annotations=READ)
    async def search_kroger_products(
        store_id: Annotated[str, Field(pattern="^[0-9]{8}$", description="Kroger locationId including leading zeros")],
        queries: Annotated[list[Annotated[str, Field(min_length=1, max_length=120)]],
                           Field(min_length=1, max_length=15, description="One search term or UPC string per grocery")],
        limit: Annotated[int, Field(ge=1, le=8, description="Candidates per grocery")] = 3,
    ) -> Products:
        """Look up prices, stock and shelf locations. Batch up to 15 groceries. Check each status and match."""
        terms = [q.strip() for q in queries]
        if not all(terms):
            raise ToolError("Empty grocery query")
        args = SimpleNamespace(store=store_id, limit=limit)
        results = await lookup(kroger.batch, terms, args)
        return Products(locationId=store_id, results=results)

    return server.streamable_http_app(
        stateless_http=True, json_response=True, max_request_body_size=65536,
        transport_security=TransportSecuritySettings(
            allowed_hosts=[urlsplit(base).netloc], allowed_origins=[base, "https://gemini.google.com"]
        ),
    )
