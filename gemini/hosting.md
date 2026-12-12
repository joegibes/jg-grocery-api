# Hosting the Kroger MCP server for Gemini

Research and deployment tests, December 12, 2026. Prices are USD before credits and taxes. The target is a personal grocery assistant used occasionally, with no idle server to maintain and a quick first lookup.

**Test Cloudflare Workers Free before porting the server.** A direct Worker request avoids the Google networking startup delay we measured. Kroger acceptance from Workers remains untested. The proven cloud configuration is Cloud Run with Direct VPC and automatic Public NAT. It worked twice, but the first lookup took 34 seconds.

## Which part needs hosting?

The local [Python skill](../skills/kroger-grocery/SKILL.md) contacts Kroger from the user's machine and needs no hosted component. [Gemini Apps skills](https://support.google.com/gemini/answer/17094296?hl=en) restrict scripts from making internet requests. A [Gemini custom connected app](https://support.google.com/gemini/answer/17209137) lets Gemini call a remote MCP endpoint. The operator runs that endpoint. Set up the connection on Gemini's web app, then use it on supported clients.

```text
Gemini  ── HTTPS + owner authorization ──>  /mcp on the host
                                               │
                                       Kroger app credentials
                                               │
                                               ├── OAuth token
                                               ├── Locations
                                               └── Products
```

Gemini authenticates the user to the MCP service. The service independently gets a Kroger client-credentials token with `product.compact`. These are separate authorization steps. The [current server](server.py) exposes read-only store and product tools over [Streamable HTTP](https://developers.google.com/connected-apps/mcp/). It reuses the CLI helper. Google never needs the Kroger client secret in the skill.

Keep credentials in [Secret Manager mounts](https://docs.cloud.google.com/run/docs/configuring/services/secrets) or [Workers secrets](https://developers.cloudflare.com/workers/configuration/secrets/). Restrict secret access to the runtime identity. Avoid logging authorization headers, tokens, link keys or shopping lists. The [personal linking option](README.md#personal-linking-on-cloud-run) stores encrypted OAuth state in a private bucket, even though product lookups are stateless. An external OAuth issuer is another option. Build artifacts and authorization state can outlive the running container. No product image storage is required.

## What the tests established

We used a store-specific search for five results for “horseradish sauce” and a nearby-store lookup. The tests exercised the HTTP clients directly, separately from Gemini account linking. The Cloud Run checks used the deployed Python image in us-central1. The NAT experiment used a temporary IAM-protected service with the same image and credentials. These are backend measurements, not end-to-end Gemini timings.

| Environment | Token | Products | Locations |
| --- | --- | --- | --- |
| Windows, installed skill and repository CLI | 200 | 200 | Not timed in this comparison |
| Windows, MCP HTTP client | 200 | 200 | Not timed in this comparison |
| Cloud Run default network, CLI and MCP clients | 200 | 403 HTML | 403 HTML in separate test |
| Cloud Run default network, IPv4 forced | 200 | 403 HTML | Not repeated |
| Direct VPC with automatic Public NAT, first call | 200 | 200, five matches | 200 |
| Same instance, next call | 200 | 200, five matches | 200 |

The installed skill used Python's default User-Agent. The repository CLI identifies the app and closes connections. The server identifies the same app and pools HTTPS connections. The CLI and server sent the same product query, bearer scheme and JSON Accept header. Both negotiated TLS 1.3. The original cloud test used IPv6 and Windows used IPv4. Forcing IPv4 in the cloud reproduced the failure. Windows and Linux used different Python and OpenSSL patch versions. Changing the cloud network while keeping the image fixed gave the most useful comparison.

Kroger's [troubleshooting guide](https://developer.kroger.com/documentation/support/api-troubleshooting/troubleshooting) shows a JSON missing-scope error. Our denied requests returned an HTML access-denied response with `AkamaiGHost`; the OAuth endpoint returned JSON successfully. The registered [Products](https://developer.kroger.com/api-products/api/product-api-public) scope was present and [Locations](https://developer.kroger.com/api-products/api/location-api-public) required no separate scope for these successful requests. A failed search says nothing about inventory.

The evidence points to an edge decision sensitive to the network path. It does not identify Akamai's rule, prove a particular IP had a bad reputation, or guarantee that subsequent addresses will work. Google [explicitly warns about shared outbound addresses and third-party HTTP 403s](https://docs.cloud.google.com/run/docs/configuring/networking-best-practices#isolate-outbound-internet-traffic). An [Azure developer reported similar Kroger behavior](https://stackoverflow.com/questions/60130527/403-forbidden-when-accessing-kroger-api-from-azure-hosted-net-core-3-1-app/63112414) at the token endpoint. That report has no confirmed cause.

## Cloud Run networking and latency

The public URL that Gemini calls is the **inbound** path. Kroger sees the **outbound** path from the host. Changing who can invoke the service does not change that source address.

- **Default Cloud Run** uses a regional pool of outbound addresses shared by serverless workloads.
- **Direct VPC with `private-ranges-only`** sends private destinations through the virtual network. A public Kroger request still uses the default internet route.
- **Direct VPC with `all-traffic`** routes public requests into the VPC too. Our test used a regional IPv4-only /26 subnet and Public NAT restricted to that subnet with automatic addresses. No connector VM or manually reserved public IP was required. This setting also affects calls to other public services such as OAuth providers.
- **Manual static IP assignment** keeps a predictable address for services that require an allowlist. It wasn't necessary for our two successful calls. Google documents [static outbound IPs](https://docs.cloud.google.com/run/docs/configuring/static-outbound-ip) and [Cloud NAT integration requirements](https://docs.cloud.google.com/nat/docs/nat-product-interactions#interactions-direct-vpc).

| Observed time | First request | Next request |
| --- | ---: | ---: |
| Caller elapsed | 34.062 s | 0.651 s |
| Handler start to OAuth response | 33.217 s | 0.086 s |
| Additional time for Products and Locations combined | 0.699 s | 0.496 s |

The first request reached a process already about 7.6 seconds old after deployment. This sample measures network readiness and application work, including possible retries. It cannot isolate provisioning time or predict every scale-from-zero request. Google [documents 30-second or longer startup delays with Direct VPC and Cloud NAT](https://docs.cloud.google.com/run/docs/configuring/vpc-direct-vpc#limitations). A startup probe can keep requests away from an unready process but the user may still wait. A connector or warm instance adds baseline costs. For occasional shopping, check first-call latency before optimizing throughput.

## What costs money at low volume?

Scaling a service to zero stops its instance compute. The VPC, subnet, router and NAT configuration persist until removed. Direct VPC has no always-on connector VM. [Automatic NAT allocation](https://docs.cloud.google.com/nat/docs/ports-and-addresses) adds addresses when needed and releases them when port assignments allow it. An idle timer for the container is not a release deadline for its network addresses.

| Component | Published rate or illustrative cost |
| --- | --- |
| Request-based Cloud Run | Light use may fit the [free allowance](https://cloud.google.com/run/pricing). Check other usage on the billing account. |
| Public IP used by NAT | $0.005 per allocated hour. 10 hours costs $0.05. A continuous 730 hours costs $3.65. |
| Public NAT gateway | $0.0014 per assigned VM-hour up to 32 VMs, then $0.044 per gateway-hour. One continuous unit would add $1.022 over 730 hours. |
| NAT processing | $0.045 per GiB in both directions. At 1 MiB total per lookup, 20 lookups cost about $0.00088 and 100 cost $0.0044 for processing alone. |

Sources include [Cloud NAT pricing](https://cloud.google.com/nat/pricing) and [external IP pricing](https://cloud.google.com/vpc/network-pricing#ipaddress). Google's VM-based table does not establish the exact number of billed gateway hours for this serverless workload. The $4.67 combined example assumes one public IP and one gateway billing unit continuously for a month. It is neither a minimum nor an observed bill. Count upstream calls, including tokens and one search per distinct term, when estimating traffic. Internet transfer, build images, storage, secrets and logging can add charges.

**Which free hour applies?** In Iowa, Google's [external IP table](https://cloud.google.com/vpc/network-pricing#ipaddress) lists the first hour per month per account free for an unused reserved static external IPv4 address, then $0.01/hour. The separate Cloud NAT row lists $0.005/hour with no free hour stated. An internal subnet address falls outside both categories.

**Idle observation.** The gateway had zero public addresses before deployment and one during the test. The public IP still showed `IN_USE` 151 seconds after manual scaling to zero. We removed the gateway and verified the external address disappeared. This ended the experiment before automatic public release could be measured. Cloud Run separately retained an internal subnet reservation. Its lifetime does not establish public IP billing time. No invoice was measured.

A [Cloud Run spend cap](https://docs.cloud.google.com/run/docs/configuring/billing-settings#budget-spend-caps) should not be treated as a project-wide guarantee. For a dedicated project being retired, [unlinking billing](https://docs.cloud.google.com/billing/docs/reference/rest/v1/projects/updateBillingInfo) stops billable activity. Earlier usage can post later and [hosted resources can be lost](https://docs.cloud.google.com/billing/docs/how-to/modify-project#disable_billing_for_a_project). Keep source and recovery information independently.

## Would Workers have the same cold start?

**Ordinary Workers do not provision the Google Direct VPC and NAT path.** A Worker calling Kroger directly uses [Cloudflare's isolate runtime](https://developers.cloudflare.com/workers/reference/how-workers-works/) and provider-managed outbound HTTP. Initialization, DNS, TLS and upstream response time still matter. No Worker was deployed or timed in this investigation. Forwarding a Worker to the original Cloud Run backend would retain that backend's delays.

The important distinction is the address Kroger sees. [Cloudflare describes shared network egress](https://blog.cloudflare.com/cloudflare-servers-dont-own-ips-anymore/#sharing-an-ip-inside-data-center). Ordinary public `fetch()` has no documented per-Worker dedicated IP guarantee. It might succeed or receive another 403. [Workers VPC network bindings](https://developers.cloudflare.com/workers-vpc/configuration/vpc-networks/) can route public calls through Cloudflare Gateway. [Dedicated Gateway egress IPs](https://developers.cloudflare.com/cloudflare-one/traffic-controls/egress-policies/dedicated-egress-ips/) require a Zero Trust Enterprise add-on. The ordinary $5 Workers plan does not include that feature. There is no measured cold-start result here for the enterprise path.

[Workers Free](https://developers.cloudflare.com/workers/platform/pricing/) allows 100,000 requests per day with 10 ms of CPU per invocation. Network waiting is excluded from CPU time. Check [memory and subrequest limits](https://developers.cloudflare.com/workers/platform/limits/) as well as CPU for OAuth, validation and batch processing. The existing Python container would need adaptation. Cloudflare offers [Streamable HTTP MCP handlers](https://developers.cloudflare.com/agents/model-context-protocol/protocol/transport/).

Before a port, use a private Worker test with secret bindings. Repeat the same token, store and product requests. Record only status, response type, counts and timing. Repeat after an idle interval. If the results hold, verify owner-only OAuth, state persistence, revocation, secret handling and first-call latency through Gemini itself. Preserve the standalone CLI.

## Other hosting options

- [Tailscale Funnel](https://tailscale.com/docs/features/tailscale-funnel) provides a public HTTPS URL on all plans. [Cloudflare Tunnel](https://developers.cloudflare.com/tunnel/) can publish a home service through an outbound tunnel. Both keep Kroger requests on the host's own connection. The host must stay awake and online. Keep MCP authorization enabled and expose only the intended service. Neither tunnel was tested here.
- [GitHub Pages](https://docs.github.com/en/pages/getting-started-with-github-pages/what-is-github-pages) serves static files. It cannot run this server or protect a client secret in browser code.
- For local use, the CLI avoids hosting, public endpoints and idle cloud charges entirely.
