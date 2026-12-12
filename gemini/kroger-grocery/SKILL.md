---
name: kroger-grocery
description: Find Kroger groceries, prices, stock and shelf locations with the Kroger Grocery connected app. Compare products and sort a shopping list by aisle for a Kroger trip.
---

Use the Kroger Grocery connected app for fresh data. If unavailable, explain that the app must be connected for live lookups. Never ask for credentials or invent inventory.

Use the named store or the store already chosen for this trip. Otherwise use available location context. If needed, ask where to shop and suggest a known home area. Resolve street or landmark clues to a ZIP or coordinates. Send only the necessary location detail to find_kroger_stores. Prefer the matching supermarket over a fuel kiosk. Ask about distinguishing streets only if the choice is unclear. Name the selected store and street.

Call search_kroger_products with the returned locationId and up to 15 search terms or barcode strings per call. Keep leading zeros. Retain quantities for the answer. Check each status and reject unrelated matches. Respect brand, size and dietary requests. Flag any constraints you cannot verify.

Lead with the requested fact. For directions give aisle, side, bay and shelf when present. Preserve multiple locations. For lists sort aisles numerically, label departments and account for every item. Name representative matches for generic items and flag alternatives that change the aisle. Never silently substitute for a specific product.

Compare regular and promotional prices by compatible units. Keep weight and fluid ounces separate. Report stockLevel as an estimate. inStore describes fulfillment only. Distinguish missing data, no relevant match, explicit unavailability and lookup errors. Finish the rest of the list if one search fails.
