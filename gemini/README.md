# Kroger Grocery for Gemini Apps

Gemini reads [the shopping skill](kroger-grocery/SKILL.md) and calls two read-only tools on your HTTPS server. The server imports the [same Python helper](../skills/kroger-grocery/scripts/kroger.py) as the Codex skill. Each search uses Kroger's public APIs. No database, grocery photos, cart access or saved trip history are needed.

[Gemini skill uploads](https://support.google.com/gemini/answer/17094296?hl=en) cannot make external requests from scripts. The [custom connected app](https://support.google.com/gemini/answer/17209137) provides that capability. You need an eligible US personal account, age 18+, English and history enabled. Set up the app on the web, then use it on web or mobile.

## What runs where

- Gemini calls `find_kroger_stores` with a ZIP, coordinates or location ID. It calls `search_kroger_products` with the selected ID and up to 15 terms or barcodes. The server receives these arguments. Send only the grocery and location details needed.
- The official Python MCP SDK serves stateless Streamable HTTP at `/mcp`. The public discovery endpoint is `/.well-known/oauth-protected-resource/mcp`. Choose built-in personal linking or an external OAuth issuer.
- The server authenticates independently to Kroger. Kroger sees location and product queries. Keep its secrets out of Gemini, URLs, source control, build contexts and logs. The app does not persist queries. Your providers may retain operational logs.

## Personal linking on Cloud Run

Use this mode for a single owner. Anyone with the linking key can approve a connection. Keep the value private. Start linking from Gemini and check the server hostname before entering the key.

1. Follow steps 1 and 2 below. Create a third secret called `grocery-link-key` containing 32 cryptographically random bytes encoded as 64 hexadecimal characters. Give the runtime account read access to that secret.
2. Create a dedicated private Cloud Storage bucket with public access prevention. Grant the runtime account Storage Object User on that bucket only. The server stores encrypted OAuth client and grant state in `oauth.bin`. Generation checks prevent double redemption. The object contains no shopping data.
3. Skip external issuer setup. In the deployment command below replace the issuer, owner and client variables with `OAUTH_BUCKET=YOUR_BUCKET,LINK_KEY_FILE=/secrets/link/value`. Add `,/secrets/link/value=grocery-link-key:1` to the secret mounts. Keep the origin and both Kroger mounts.
4. Add the MCP URL in Gemini Connected Apps. Leave Advanced features empty. Retrieve the linking key in Secret Manager and enter it only in the approval form on your server. Registering a client alone grants no grocery access. The server accepts production Google account-linking callbacks only.

The access token lasts one hour. The refresh grant expires after 90 days without use. Disconnecting revokes the grant. The server permits 32 live registrations. Unlinked registrations expire after an hour. If the key leaks, withdraw the service, rotate the key and use a fresh private bucket before restarting. A different key cannot decrypt existing grants.

## Cloud Run deployment with an external issuer

This example uses a dedicated Auth0 tenant for sign-in. Equivalent issuers must provide the same token claims, discovery and key paths. This is a deployment recipe. Verify account linking with your provider before relying on it.

1. Choose a billing-enabled Google Cloud project and enable Cloud Run, Artifact Registry, Cloud Build and Secret Manager. Use a dedicated runtime service account with Secret Manager Secret Accessor granted on only two secrets. In Secret Manager create `kroger-id` and `kroger-secret` with your Kroger application ID and secret. Use a different Kroger application for the server if you want independent rotation.
2. Determine your [Cloud Run origin](https://docs.cloud.google.com/run/docs/triggering/https-request) in advance. For the example below it is `https://kroger-grocery-PROJECT_NUMBER.us-central1.run.app`. Use the numeric project number. The canonical resource and OAuth audience are that exact origin plus `/mcp`.
3. Register an RS256 API in Auth0 with that identifier and permission `grocery:read`. Enable the [Resource Parameter Compatibility Profile](https://support.auth0.com/center/s/article/mcp-audience-error-with-auth0). If a client omits the resource parameter, configure the default audience only in a dedicated tenant. Create a regular web application for Gemini with authorization code, S256 PKCE and the read scope. Configure only the exact official Google callback URI for your connection. See [Google's OAuth guide](https://developers.google.com/connected-apps/mcp/oauth). If the callback is only visible during linking, inspect the requested redirect URI, check it against Google's documented host and path, add it to the allowed callbacks and retry. Avoid wildcards.
4. Set the four non-secret configuration values below. The owner is the exact Auth0 user ID (`sub`), not an email address. Use the application ID as `MCP_CLIENT_ID`. The server requires an access token with the configured issuer, audience, owner, authorized client (`azp` or `client_id`), expiry, issued-at time and space-delimited scope. The client secret for this application belongs in Gemini's advanced linking settings only.
5. Deploy from a minimal staging directory. These shell commands are for Bash or Cloud Shell from the repository root with the intended project selected. Replace the example values. The service accepts public HTTP traffic so Google can discover it and negotiate OAuth. Application authorization protects the tools. Do not disable that check.

```bash
set -eu
ORIGIN="https://kroger-grocery-$(gcloud projects describe "$(gcloud config get-value project)" --format='value(projectNumber)').us-central1.run.app"
ISSUER='https://YOUR-TENANT.us.auth0.com'
OWNER='auth0|YOUR_USER_ID'
CLIENT='YOUR_AUTH0_APP_ID'
ACCOUNT='grocery-runtime@YOUR_PROJECT_ID.iam.gserviceaccount.com'

stage=$(mktemp -d)
mkdir -p "$stage/gemini" "$stage/skills/kroger-grocery/scripts"
cp gemini/Dockerfile "$stage/"
cp gemini/server.py gemini/personal.py gemini/requirements.txt "$stage/gemini/"
cp skills/kroger-grocery/scripts/kroger.py "$stage/skills/kroger-grocery/scripts/"
gcloud run deploy kroger-grocery --source "$stage" --region us-central1 \
  --service-account "$ACCOUNT" --no-invoker-iam-check --cpu-throttling \
  --min 0 --max 1 --concurrency 4 --cpu 1 --memory 512Mi \
  --set-env-vars "MCP_ORIGIN=$ORIGIN,MCP_ISSUER=$ISSUER,MCP_OWNER_SUB=$OWNER,MCP_CLIENT_ID=$CLIENT,KROGER_CLIENT_ID_FILE=/secrets/id/value,KROGER_CLIENT_SECRET_FILE=/secrets/secret/value" \
  --set-secrets '/secrets/id/value=kroger-id:latest,/secrets/secret/value=kroger-secret:latest'
curl -fsS "$ORIGIN/.well-known/oauth-protected-resource/mcp"
curl -i -X POST "$ORIGIN/mcp"
```

Confirm that metadata identifies the expected issuer and resource, and that the second request gets HTTP 401 with a Bearer challenge. Check the deployed URL before proceeding. If it differs, align the origin, audience and app URL.

[Cloud Run](https://docs.cloud.google.com/run/docs/host-mcp-servers) can scale to zero. Request billing still counts cold starts and unauthorized requests. A maximum instance setting and budget alerts help manage spending but do not guarantee zero charges. Standard source deployment stores a container image in Artifact Registry. Review build storage and set cleanup rules for old images. [Mounted secrets](https://docs.cloud.google.com/run/docs/configuring/services/secrets) allow rotation without embedding values in a revision.

## Connect and verify

1. On the Gemini website, open Settings → Connected Apps → Custom apps. Add the HTTPS URL ending in `/mcp`. For personal linking leave Advanced features blank. Only use those fields for a pre-registered external OAuth client. Never enter the Kroger credentials there.
2. Under Skills → Create → Upload, choose just [SKILL.md](kroger-grocery/SKILL.md). Keep the CLI and server files out of the upload.
3. Use [Gemini Developer Mode](https://developers.google.com/connected-apps/mcp/dev-mode) to check both tool schemas and read-only annotations. Try “Find a Kroger near 45202 and group milk, eggs and bananas by aisle.” Check the selected address, list completeness and missing stock fields. Use @ to select the app explicitly if needed.
4. If sign-in fails, check the exact callback, issuer trailing slash, resource and client. HTTP 401 means missing or rejected credentials. HTTP 403 can indicate missing scope or an unapproved origin. Diagnose with claim names and error codes. Never paste tokens into chat.

Check a real store and product before relying on a deployment. A successful tool listing only verifies the MCP connection. In a Cloud Run test, Kroger issued an OAuth token but returned HTTP 403 with HTML for both data endpoints, while the same credentials worked locally. If reproduced, record the UTC time, request path and any support reference, then check with Kroger about access from the hosting environment. Treat failed lookups as unknown availability.

## Local checks

From the repository root with Python 3.13 and uv installed:

```sh
uv run --no-project --with-requirements gemini/requirements.txt python -m unittest gemini.test_server gemini.test_personal -v
python -m unittest discover -s tests -v
```

The HTTP tests use synthetic signed tokens and in-process requests. No cloud account or Kroger credentials are required. To run behind an existing HTTPS proxy, set the same environment variables, preserve the public Host header and run the following on the proxy host:

```sh
uv run --no-project --with-requirements gemini/requirements.txt python -m uvicorn gemini.server:create_app --factory --host 127.0.0.1 --port 8080 --no-access-log
```

To update the isolated pins, run `uv pip compile --universal --python-version 3.13 gemini/requirements.in -o gemini/requirements.txt --no-header` and repeat the tests.
