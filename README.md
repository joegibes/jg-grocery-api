<img src="assets/icon.svg" width="64" height="64" alt="">

# Kroger Grocery

Check grocery prices, stock and shelf locations through Kroger’s Public API. Use the local Codex skill or [set up the Gemini skill and connected app](gemini/README.md). Both use the same Python lookup code.

> I'm shopping at Kroger in downtown Cincinnati. Group milk, bananas and horseradish sauce by aisle. Which sauce is cheapest per ounce?

The agent finds the store, checks relevant products, and flags missing or ambiguous results. Stock levels are estimates. In-store fulfillment alone doesn't establish availability.

## Install for Codex

1. Install Python 3.9 or later. The helper uses only the standard library.
2. Create an application in the [Kroger developer portal](https://developer.kroger.com/) with access to the public Products and Locations APIs. The helper requests the `product.compact` scope.
3. Supply `KROGER_CLIENT_ID` and `KROGER_CLIENT_SECRET` in the agent process environment through your secret manager. Alternatively, set the matching variables ending in `_FILE` to paths to private files outside the repository, one value per file. A host with secure prompts can supply these on demand. Keep credentials out of chat and source control.
4. Copy [skills/kroger-grocery](skills/kroger-grocery) into one [Codex skills directory](https://learn.chatgpt.com/docs/build-skills), such as `~/.agents/skills/kroger-grocery`. Open a fresh session and check for `$kroger-grocery`.

Ask naturally or mention `$kroger-grocery` explicitly. Location context and secure prompts depend on your host. The helper sends store queries, location filters and product searches to Kroger. It keeps the OAuth token in memory for one run.

## Check the helper

From the repository root, run:

```sh
python skills/kroger-grocery/scripts/kroger.py --help
python skills/kroger-grocery/scripts/kroger.py stores --zip 45202
python -m unittest discover -s tests -v
```

The store query uses live credentials. The tests run offline with synthetic responses.

Independent project. [Apache License 2.0](LICENSE).
