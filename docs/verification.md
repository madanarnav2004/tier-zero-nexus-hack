# Tier Zero verification · December 20, 2026

## Public HTTPS run

I opened the [public service](https://tier-zero-public-ad24jcy7vq-el.a.run.app/) in two fresh browsers on December 20. Each scanned [Needle Studio](https://github.com/madanarnav2004/needle-studio/tree/cf72a71a1efe35c384bc17cd805229495f4b9c18) and connected to a different workspace. I checked the URL and agent prompt in the first browser, set the desk’s OpenAI client to that HTTPS base URL and clicked the pickup buttons. The other dashboard stayed at zero requests with no price or race. Its budget was untouched.

The first request started at 17:57:49 UTC and the last at 17:58:52 UTC. The 40 requests used one worker and no restarts. All 21 Fireworks responses reported `deepseek-v4p1-flash-1214-ultrafast`. I recomputed each charge from the response model, logged usage and pricing file. Turn off persisted across a reload.

| Observed on this lookup | Result |
| --- | ---: |
| Exact comparisons | 20 of 20 |
| [Race](public-race.jpg), all 20 logged costs | $0.001470000 |
| Race, retaining the twentieth cost | $0.000046875 |
| List-price difference for that replay | −96.8% |
| [Live](public-live.jpg), code answers with `forwarded=0` | 19 |
| Live model checks | 1, agreed |
| Tokens on all 21 model calls | 2,053 |
| Spent at list price | $0.001543875 |
| Estimated saved, 19 × measured average | $0.001396839286 |

The replay reuses logged costs and sends no extra requests. The live estimate excludes hosting charges and credits. An earlier test hit a snapshot write limit. The app got a response through fail-open, but the last call lacked a durable receipt. That earlier workspace contributes no rows to these figures. The public proxy now spaces storage writes. Its code latency field measures the lookup before the durable write and network delivery.

### Connect shortcuts

**See a historic run** reads [the 40 recorded rows](../needle-run.json) from the public run above. The server recalculates the race and totals from logged usage. I clicked through the recording in a fresh public workspace and verified that the entire live state was unchanged, including zero requests and all 21 attempts remaining.

In that same workspace I chose **Send a request**, selected `collected` and sent one real request. Fireworks returned HTTP 200 and reported `deepseek-v4p1-flash-1214-ultrafast`. The log showed one agreement, 97 tokens and $0.000072375 at list price. Compare showed 1 of 20 and 20 attempts remained. This separate check contributes no rows to the recorded run.

## Local recording

[Desktop race](race.png) · [390 px race](race-390.png) · [Live](live.png) · [390 px live](live-390.png)

I started `python3 -IB server.py --new-take` on loopback and confirmed that `recording_log` had zero rows. I scanned [Needle Studio at cf72a71](https://github.com/madanarnav2004/needle-studio/blob/cf72a71a1efe35c384bc17cd805229495f4b9c18/shop/pickup.py#L7), connected the dashboard and used the actual pickup desk buttons in Chromium. The bundled desk uses the official OpenAI SDK with its base URL changed. This example was written to fit the one lookup pattern V0 recognizes.

The new take ran from 15:20:34 to 15:23:42 UTC. I restarted the proxy manually after each of six groups of three provider attempts. The seventh process handled the final two comparisons and the live sample. The previous run contributed no rows. Opening the UI and viewing the race made no inference calls.

| Observation from this take | Result |
| --- | ---: |
| Compare, exact text agreements | 20 of 20 |
| Compare, differences | 0 |
| Measured model latency during Compare | 1,139–2,092 ms |
| Live requests answered by code with `forwarded=0` | 19 of 20 |
| Logged code latency | 0.207–0.464 ms |
| Live model checks | 1, agreed |
| Provider calls since Connect | 21 |
| Total provider tokens since Connect | 2,080 |

The code timing is the proxy’s measured handling time. Browser and SDK round trips add time. After the run, a manual restart returned the site to Ready. Serving by code requires a new **Turn on** click.

## Rechecking the arithmetic

All 21 Fireworks responses reported `deepseek-v4p1-flash-1214-ultrafast`. I checked [pricing.json](../pricing.json) against the [Fireworks rate card](https://fireworks.ai/pricing) on December 20 and recalculated every priced receipt using the reported model. The per-million rates were 0.375 for uncached input, 0.0075 for cached input and 1.50 for output, in USD. Each recalculated amount matched the stored integer in trillionths of a dollar.

| Scope | Exact logged or calculated amount |
| --- | ---: |
| Nexus Auto, all 20 comparison calls | $0.0015045 |
| Tier Zero + Nexus Auto, retaining comparison 20 | $0.000057375 |
| Relative difference for this comparison set | −96.2% |
| Since Connect, 21 model calls at list price | $0.001584375 |
| Since Connect, estimated value of 19 code answers | $0.001433482143 |

The race uses logged comparison costs. It keeps only the twentieth cost in this set. Nineteen of twenty model calls drop out by design. The percentage varies with token usage, including the cost of the retained call. It says nothing about unrelated calls or other apps.

The actual live check cost $0.000079875 at list price. Spent includes that response and all 20 comparisons. Estimated Saved equals 19 times the measured mean for those 21 matched calls, rounded to the nearest trillionth of a dollar. These estimates exclude credits, invoices and infrastructure. Unknown pricing or incomplete usage suppresses dollar totals.

To inspect a fresh local recording, open the ignored database read-only after the run.

```sh
sqlite3 -readonly -header -column traffic.sqlite3 <<'SQL'
SELECT mode, route, forwarded, comparison, count(*) AS requests, sum(cost_pico) AS pico
FROM recording_log GROUP BY mode, route, forwarded, comparison;

SELECT id, model, usage, cost_pico FROM recording_log
WHERE mode='compare' AND comparison='same' ORDER BY id LIMIT 1 OFFSET 19;

SELECT id, status, route, forwarded, comparison, round(latency_ms,3) AS ms
FROM recording_log WHERE mode='on' ORDER BY id;
SQL
```

## Coding evidence and prior work

The starting materials included the Python scanner, local test console and tests. The dashboard adapts the earlier Tier Zero landing page’s lettering, colors and three-band canvas. The [new cover](landing.jpg) reuses the team’s earlier Stripe build layout. The Fireworks mark beside Nexus Auto comes from [Nexus](https://nexus.fireworks.ai/) and identifies the independent router. The included [DM Sans](../web/fonts/dm-sans.txt), [IBM Plex Mono](../web/fonts/ibm-plex-mono.txt) and [Instrument Serif](../web/fonts/instrument-serif.txt) faces carry their original licenses.

The new work includes the forwarding proxy, traffic accounting, SDK app, repository intake, comparison and sampling controls, dashboard, deployment tools, bounded JS/TS support and local GitHub sign-in. Codex assisted with implementation and testing.

For the pitch pass, I used the Nexus CLI’s Codex provider in an isolated Codex home and a copy of the dashboard files. `nexus codex status --json` reported Fireworks, `auto` and keychain authentication. `nexus codex usage --last-n 1 --json` identified seven Fireworks requests in that coding session, all requesting `auto` and reporting `deepseek-v4p1-flash-1214-ultrafast`. The session wrote the introductory copy, its dismissal behavior, both lane names and browser checks. I reviewed the patch, adjusted layout and reran the suites. That evidence covers this session only. Earlier commits have no verified Nexus attribution.

**TODO** · The Nexus website required a separate browser sign-in. Each contributor needs their own Analytics → Usage and Savings captures for the [private submission](https://ultra-fast-buildathon.fireworks.ai/what-to-submit). The CLI report and application screenshots serve different purposes. Contributor eligibility and acceptance of prior work remain unverified under the [event rules](https://ultra-fast-buildathon.fireworks.ai/rules).

## Checks

- `python3 -B -m unittest discover -s tests -v` and `python3.13 -B -m unittest discover -s tests -v` passed all 78 tests on each interpreter. The forced exception tests covered local and hosted routing using a local test receiver. The unmodified request still reached that receiver. Disagreement, Turn off, sampling, retention, recording reset and the caps were exercised in isolation.
- `node tests/public.cjs` checked the cover, motion controls, scan, both copy actions, the read-only recording, the single-request flow including failed authentication, the 21-call cap, workspace isolation and restart at desktop and 390 px.
- `node tests/dashboard.cjs` passed desktop and 390 px Chromium runs. It checks the one-time pitch, both italic phrases, aligned lane names, two-significant-figure totals, full amounts in Details, holds, approval, immediate Turn off and reduced motion. `node tests/ui.cjs` passed its separate legacy journey with 33 browser POSTs and 24 local receiver receipts. Test traffic never enters the live ledger.
- I compared the dashboard with the original landing at desktop width and checked the phone layout. The recording uses the public repo, the real desk and the real proxy. The screenshots in this folder come from the measured run.
- I checked all reachable Git history in the original workspace and a fresh mirror of the public Needle Studio repository with Gitleaks, file history inspection and an in-memory comparison against the local application credential. No tracked environment file or matching key was found. Earlier workspace commits contain deployment identifiers and an author email. The public export excludes that history, local logs and archived test captures. The original history was preserved.
- The [private deployment (IAM)](https://tier-zero-nexus-ad24jcy7vq-el.a.run.app) returned HTTP 403 without authentication. It remains separate from the public dashboard. Private repository scanning remains unverified.
