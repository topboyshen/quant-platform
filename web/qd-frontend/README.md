# Retired QuantDinger UI

[The application frontend](../../app/frontend/) serves the current UI. This directory preserves the older component sources, static assets and tests for reference. The Vue 2 browser application, development server and packaging commands were retired. The last full build tree is available in the Git history at `088cc777`.

The [Vue 2 compiler advisory](https://github.com/advisories/GHSA-g3ch-rx76-35fx) lists no patched version. This package has no production dependencies. Its locked development dependencies support local tests only. The reactivity tests mount the archived component options in a Vue 3 renderer without a browser. SFC checks cover the templates used in those tests. They do not establish compatibility of the full historical UI with Vue 3.

## Offline checks

From this directory in a full checkout, use Linux, Python 3.12 (`python3`), Node 22 and the pnpm version pinned in `package.json`. Python uses the standard library only.

```sh
pnpm install --frozen-lockfile --ignore-scripts
pnpm test
pnpm run encoding:audit
```

`pnpm test` runs every `tests/unit/*.test.mjs` file. The tests require no other checkout, server, Docker daemon, database or network access. The older `pnpm run test:unit` shortcut runs the strategy helper alone. CI also checks for skipped tests, runs `pnpm audit` and renders both Compose configurations to check the frontend probes.

| Cross-project check | Inputs in this repository |
|---|---|
| Nginx proxy and health probes | [Reference template](deploy/nginx-docker.conf.template) and the [two execution Compose files](../../execution/quantdinger/). The template is a test input. Compose references a prebuilt image. |
| Research handoff to backtest | [Synthetic strategy sources and compile receipts](qa/research-link/fixtures.mjs) |
| nnG8 reports and sync health | [Offline replay](qa/nng8/replay.py) uses the archived v2 reader, backend projection and the [existing writer](../../ops/opt/quant-nng8-sync-writer/sync/writer.py) in a temporary directory. The transport supplies local bytes. |

The October 2026 archive supplied the proxy template, research fixtures and nnG8 test helpers. The test copy of the backend includes the projection and its error type only. The earlier reader under `ops/` belongs to the writer snapshot and predates the v2 report contract.

## Replay an original capture

The default and CI input is a deterministic **synthetic** bundle with 107 distinct paragraphs, sealed summary counts and frozen calibration. It exercises the legacy report format and checks every paragraph fingerprint. This verifies behavior, without establishing the identity of a historical report.

To verify the exact historical input, keep the original file outside the checkout and run locally on Linux.

```sh
NNG8_TEST_CAPTURE=/absolute/path/to/strict-source-bundle.json pnpm run test:capture
```

The capture command requires the original SHA-256 `64a1a9cdf781bc57e66906d38547bdf886270573199f26d3ccb93aefb25f13dd`. Missing, unreadable, linked, oversized or mismatched files fail the run. Explicit input never falls back to the synthetic bundle. Keep the capture out of Git and CI.
