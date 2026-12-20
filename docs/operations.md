# Running Tier Zero

## Evidence and holds

- Scan resolves the public HEAD, downloads the pinned tarball anonymously, rejects links and unsafe paths, and removes the temporary tree. Limits include 5 MB compressed and 12 MB expanded. GitHub may return the same 404 for a missing and a private repository.
- The bounded Python AST scanner accepts one literal dictionary and one supported `responses.create(...).output_text` function. The repository never runs. A scan describes that commit only. Rescan when changing code.
- Matching requires the scanned model, the exact rendered instruction or system message and one known string. Extra options, history, tools, malformed requests and streams pass through. Only a complete plain-text answer counts.
- Compare needs 20 exact agreements. A disagreement immediately blocks the whole model and instruction contract across scans, paths and restarts. Each disputed input must match again, and 20 clean comparisons must accrue after the last difference. Fresh approval is always required. Restarting an active proxy returns it to Compare. Click the logo to scan another repository once code is off.
- The race uses existing comparison rows in order and keeps each twentieth actual cost. It sends nothing. Most of the percentage follows from keeping one in twenty. Different token counts change the exact ratio. Live counts use the connection’s recorded upstream attempts and local answers. Spent sums measured list prices. Saved multiplies local answers by the site's measured mean. These are list-price estimates, independent of credits or discounts. Unknown models and incomplete accounting show no dollar totals. See [pricing.json](../pricing.json) and the [Fireworks rate card](https://fireworks.ai/pricing).
- `traffic.sqlite3` is ignored by Git. It retains request metadata and answers for 30 days, including matched status, mode, route, model, numeric usage, latency, comparison and cost in trillionths of a US dollar. It does not save headers, prompts or raw bodies. Unresolved holds retain a contract fingerprint and status after the answer expires. Keep this single-operator server on loopback. Use a trusted machine and avoid sensitive application data.

## Local GitHub sign-in

Public scans stay anonymous. For an inaccessible repository, **Sign in with GitHub** starts [GitHub Device Flow](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-user-access-token-for-a-github-app#using-the-device-flow-to-generate-a-user-access-token). You can also select sign-in under **Scan details**. Confirm the code on GitHub. The local proxy uses the resulting authorization for that one requested snapshot. The access token, refresh token and temporary archive URL are never persisted. The downloaded archive and working tree are removed. The scan report, including the matched function and dictionary, remains in local SQLite until replaced or reset.

The GitHub App is restricted to the owner's account and read-only code and metadata. The owner selected only Needle Studio for installation. A private repository has yet to be verified. Access to private repositories depends on both the user's access and the installation selection. The hosted service is public-repository-only.

## JavaScript and TypeScript

The scanner also recognizes a small, complete JS or TS module of this form in `.js`, `.mjs` or `.ts`. It accepts a literal dictionary, one async function and an awaited SDK Responses call. The template must use JSON.stringify so the rendered text is exact. Wrappers, arbitrary imports, expressions, additional properties and dynamic inputs do not qualify.

```ts
const LABELS = { making: "Being made", ready: "Ready for pickup" } as const

export async function label(client: OpenAI, status: string) {
  return (await client.responses.create({
    model: "auto",
    input: status,
    instructions: `Return only the exact label from ${JSON.stringify(LABELS)}.`
  })).output_text
}
```

## Local controls

The proxy binds to `127.0.0.1:8765`. The desk binds to `127.0.0.1:8766`. The proxy accepts POSTs at `/v1/responses` and `/v1/chat/completions`. It forwards to the same path under `https://api.fireworks.ai/inference`. The cap is three attempts per process, including unsuccessful sends. Use `--budget 1` or `--budget 2` to lower it. After a restart, a previously active site requires another explicit **Turn on**.

To install the desk manually, run these commands after setting the key in the app's ignored environment file or your shell.

```sh
cd examples/needle-studio
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python app.py
```

## Browser checks

From the repo root, if Playwright and its Chromium build are missing, install them into a temporary folder. The isolated test receivers never use the live key or ledger.

```sh
tools=$(mktemp -d)
npm install --prefix "$tools" playwright
"$tools/node_modules/.bin/playwright" install chromium
export NODE_PATH="$tools/node_modules"
node tests/dashboard.cjs
node tests/ui.cjs
```

Set `CHROME` to the path of an existing Chromium executable to use that browser instead. The second suite checks the earlier UI in `tests/legacy`. No fixture or historical screenshot feeds the dashboard.

## Private deployment (IAM)

The [private deployment (IAM)](https://tier-zero-nexus-ad24jcy7vq-el.a.run.app) requires Google Cloud Run invocation permission. Anonymous requests return 403. Use the local proxy to evaluate the app. The remote service has a separate log, routing state and process cap. Hosted inference remains unverified.

Only an operator with an authorized gcloud login needs these variables. There are no fallback project or storage settings.

| Variable | Purpose |
| --- | --- |
| `TIER_ZERO_PROJECT` | Project ID for both link and deployment |
| `TIER_ZERO_REGION` | Cloud Run region for both |
| `TIER_ZERO_SERVICE_ACCOUNT` | Restricted runtime identity email for deployment |
| `TIER_ZERO_BUCKET` | Private snapshot bucket name for deployment |

To connect to an existing service, stop the local proxy and run `python3 -IB deploy/link.py`. It discovers the HTTPS URL of `tier-zero-nexus` in the specified project and region. [Cloud Run authentication](https://docs.cloud.google.com/run/docs/authenticating/service-to-service) uses a separate short-lived identity in `X-Serverless-Authorization`. The service removes it before forwarding the application request. Stop the link and run `python3 -IB server.py` to switch back.

`deploy/cloud-run.sh` uploads an explicit list of engine, UI and font files. A deployment can incur build, storage and hosting charges. The service scales to zero with one configured maximum instance. It snapshots SQLite to the private bucket using [object generation checks](https://docs.cloud.google.com/storage/docs/request-preconditions). Stale writers stop serving code. Cold starts restore the snapshot, prune expired requests, reset the process cap and require new approval. Idle snapshots are pruned on next use.
