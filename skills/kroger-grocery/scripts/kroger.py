"""Read-only Kroger store and product search. Python 3.9+."""
import argparse
import json
import os
import re
import sys
import time
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

BASE = "https://api.kroger.com/v1/"


class LookupFailure(Exception):
    """Only user-safe diagnostics belong here."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # Do not forward auth headers.


def request(path, auth, body=None):
    req = Request(BASE + path, body, {
        "Accept": "application/json", "Authorization": auth,
        "User-Agent": "JG-Grocery/1.0 (+https://github.com/joegibes/jg-grocery-api)",
    })
    if body is not None:
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
    for attempt in range(3):
        delay = 2 ** attempt
        try:
            with open_request(req) as response:
                result = json.load(response)
            if not isinstance(result, dict):
                raise LookupFailure("Unexpected Kroger response")
            return result
        except HTTPError as exc:
            exc.close()
            error = f"Kroger HTTP {exc.code}"
            if exc.code == 403:
                category = exc.headers.get_content_type()
                if category in ("application/json", "text/html", "text/plain"):
                    error += f" ({category})"
            if exc.code not in (429, 500, 502, 503, 504):
                raise LookupFailure(error) from None
            wait = exc.headers.get("Retry-After")
            if wait:
                if not wait.isdigit() or int(wait) > 10:
                    raise LookupFailure(error + ", retry later") from None
                delay = max(delay, int(wait))
        except (OSError, HTTPException):
            error = "Cannot reach Kroger"
        except ValueError:
            raise LookupFailure("Invalid Kroger JSON") from None
        if attempt == 2:
            raise LookupFailure(error)
        time.sleep(delay)


def open_request(req):
    return build_opener(NoRedirect).open(req, timeout=15)


def credential(name):
    value = os.getenv(name, "").strip()
    if not value and os.getenv(name + "_FILE"):
        try:
            value = Path(os.environ[name + "_FILE"]).read_text(encoding="utf-8-sig").strip()
        except (OSError, ValueError):
            raise LookupFailure(f"Cannot read {name}_FILE") from None
    if not value:
        raise LookupFailure(f"Missing {name}")
    return value


def login():
    pair = credential("KROGER_CLIENT_ID") + ":" + credential("KROGER_CLIENT_SECRET")
    basic = b64encode(pair.encode()).decode("ascii")
    result = request("connect/oauth2/token", "Basic " + basic,
                     b"grant_type=client_credentials&scope=product.compact")
    token = result.get("access_token")
    if not isinstance(token, str) or not token:
        raise LookupFailure("Kroger returned no access token")
    return "Bearer " + token


def records(path, auth, params):
    data = request(path + "?" + urlencode(params), auth).get("data")
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list) or not all(isinstance(x, dict) for x in data):
        raise LookupFailure("Unexpected Kroger data")
    return data


def stores(args, auth):
    if args.id:
        path, params = "locations/" + args.id, {}
    else:
        path = "locations"
        key = "filter.zipCode.near" if args.zip else "filter.latLong.near"
        params = {key: args.zip or args.coords, "filter.limit": args.limit}
    fields = ("locationId", "name", "chain", "address", "geolocation", "departments")
    rows = []
    for store in records(path, auth, params):
        row = {k: store.get(k) for k in fields}
        departments = [d.get("name") for d in store.get("departments") or []]
        row["departments"] = sorted(set(departments) & {
            "Bakery", "Deli", "Meat Department", "Seafood Department", "Gas Station", "Pickup"
        })
        rows.append(row)
    return rows


def product(row):
    result = {k: row.get(k) for k in ("description", "brand", "upc", "productId", "aisleLocations")}
    result["items"] = []
    for item in row.get("items") or []:
        price = item.get("price") or {}
        result["items"].append({
            "itemId": item.get("itemId"), "size": item.get("size"),
            "soldBy": item.get("soldBy"), "regular": price.get("regular"),
            "promo": price.get("promo"), "stockLevel": (item.get("inventory") or {}).get("stockLevel"),
            "inStore": (item.get("fulfillment") or {}).get("inStore"),
        })
    return result


def search(term, args, auth):
    exact = bool(re.fullmatch(r"[0-9]{8,14}", term))
    params = {"filter.locationId": args.store, "filter.limit": args.limit}
    if exact:
        # Kroger expects 13 digits even for a 12-digit barcode.
        params["filter.productId"] = term.zfill(13) if len(term) < 14 else term.removeprefix("0")
    else:
        params["filter.term"] = term
    try:
        rows = records("products", auth, params)
        if exact:
            rows = [r for r in rows if str(r.get("upc") or "").zfill(14) == term.zfill(14)]
        matches = [product(r) for r in rows]
        return {"status": "found" if matches else "no_match", "matches": matches}
    except LookupFailure as exc:
        return {"status": "failed", "error": str(exc)}
    except (TypeError, AttributeError):
        return {"status": "failed", "error": "Malformed product data"}


def batch(terms, args, auth):
    unique = dict.fromkeys(terms)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = dict(zip(unique, pool.map(lambda q: search(q, args, auth), unique)))
    return [{"query": term, **results[term]} for term in terms]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    loc = sub.add_parser("stores", help="Find stores by ZIP, latitude,longitude or location ID")
    group = loc.add_mutually_exclusive_group(required=True)
    for key in ("zip", "coords", "id"):
        group.add_argument("--" + key)
    loc.add_argument("--limit", type=int, default=5)
    for name, help_text in (("search", "Search by term or UPC"),
                            ("list", "Read a JSON array of terms or UPC strings from stdin")):
        cmd = sub.add_parser(name, help=help_text, description=help_text)
        cmd.add_argument("--store", required=True, help="Kroger location ID")
        cmd.add_argument("--limit", type=int, default=5, help="Candidates per query (default 5)")
        if name == "search":
            cmd.add_argument("term")
    args = parser.parse_args()
    if not 1 <= args.limit <= 50:
        parser.error("Use a limit of 1 to 50")
    if args.command == "stores":
        if args.zip and not re.fullmatch("[0-9]{5}", args.zip):
            parser.error("Use a five-digit ZIP")
        if args.id and not re.fullmatch("[0-9]{8}", args.id):
            parser.error("Use an eight-digit location ID")
        if args.coords:
            lat, lon = map(float, args.coords.split(","))
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                parser.error("Invalid coordinates")
        if not (args.zip or args.coords or args.id):
            parser.error("Missing location")
        return {"stores": stores(args, login())}
    if not re.fullmatch("[0-9]{8}", args.store):
        parser.error("Use an eight-digit location ID")
    terms = [args.term] if args.command == "search" else json.load(sys.stdin)
    if not isinstance(terms, list) or not terms or not all(isinstance(t, str) and t.strip() for t in terms):
        parser.error("Expected a nonempty JSON array of nonempty strings")
    return {"locationId": args.store, "results": batch([t.strip() for t in terms], args, login())}


if __name__ == "__main__":
    try:
        print(json.dumps(main()))
    except LookupFailure as error:
        sys.exit(str(error))
    except (ValueError, TypeError, AttributeError):
        sys.exit("Invalid input or unexpected response format")
