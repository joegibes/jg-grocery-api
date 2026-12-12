---
name: kroger-grocery
description: Find grocery aisles, stock and prices at Kroger, compare products or UPCs, and group shopping lists by aisle. Use for Kroger store lookups and grocery follow-ups when a Kroger trip is already in context.
---

## Find the store

Use the requested store or area, then the store established for this trip, then current location if available. If you need a location, ask once in natural language and offer a known home area as an option. No setup questionnaire.

Resolve a town, street or landmark to a ZIP or coordinates using context or an available public lookup. Use only the location detail needed. Check the returned names, addresses and departments. A nearby Kroger Fuel alone isn't the supermarket. Pick a clear match and identify the store and street in the answer. If plausible stores remain tied, ask with distinguishing streets.

## Run the lookup

Resolve `scripts/kroger.py` relative to this skill directory. Use Python 3.9+ with network access to api.kroger.com. Example commands from that directory (replace sample values):

```sh
python scripts/kroger.py stores --zip 45202
python scripts/kroger.py stores --coords 39.1031,-84.5120
python scripts/kroger.py stores --id 01400929
python scripts/kroger.py search --store 01400929 "whole milk"
python scripts/kroger.py list --store 01400929 --limit 3
```

For a list, send one JSON array of strings on stdin, e.g. `["whole milk","eggs","0001111005093"]`. Keep quantities and constraints for the answer. Use search terms or barcode strings, preserving zeros. Pass data as data, never interpolate shopping text into shell commands. Use one run per list. Read each result's status even on a successful exit.

The helper reads `KROGER_CLIENT_ID` and `KROGER_CLIENT_SECRET`. If missing, use a secure host prompt when available (T3 request_secret with separate masked fields and file delivery). Set the corresponding `KROGER_CLIENT_ID_FILE` and `KROGER_CLIENT_SECRET_FILE` process variables to the private paths. Otherwise explain local environment setup. Never request credentials in chat or print them. On authentication failure, check setup before retrying.

## Answer the shopper

- Lead with the requested fact. For directions, include aisle or department, side, bay and shelf where supplied. Preserve multiple locations. Keep shelf number distinct from position in bay. Give raw `aisleLocations` on request.
- Check relevance even for the top hit. Respect brand, size, UPC and dietary constraints. Flag unverified constraints. A generic request can use a named representative match. Show alternatives if the choice changes the aisle. Never silently replace a specified product.
- Compare size, regular price, reported promo and stock. Compute unit prices only for compatible units and sale bases. Keep weight and fluid ounces distinct. Missing prices are unknown.
- Report `stockLevel` as an indication. `inStore` is a fulfillment option. Neither guarantees a quantity. Distinguish unknown stock, explicit unavailability, no relevant match, missing shelf data and lookup failures.
- For lists, sort numbered aisles numerically, label departments, and account for every input including quantities and unresolved items. Finish the rest even when some fail. Refresh data on a new trip.
