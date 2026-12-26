# Retired QuantDinger UI

[The application frontend](../../app/frontend/) serves the current UI. This directory preserves the older component sources, static assets and tests for reference. The Vue 2 browser application, development server and packaging commands were retired. The last full build tree is available in the Git history at `088cc777`.

The [Vue 2 compiler advisory](https://github.com/advisories/GHSA-g3ch-rx76-35fx) lists no patched version. This package has no production dependencies. Its locked development dependencies support local tests only. The reactivity tests mount the archived component options in a Vue 3 renderer without a browser. SFC checks cover the templates used in those tests. They do not establish compatibility of the full historical UI with Vue 3.

## Offline checks

Use Node 22 and the pnpm version in `package.json`. Install the test dependencies from the lockfile. The tests run without a server or network.

```sh
pnpm install --frozen-lockfile --ignore-scripts
pnpm test
pnpm run encoding:audit
```

The default suite covers the strategy helper, component watchers, source rendering, transport and style compilation. The older `pnpm run test:unit` command still runs the strategy helper alone. Check the whole dependency graph with `pnpm audit`.

The larger imported test tree includes integration scenarios from a separate installation. Running `node --test 'tests/unit/*.test.mjs'` also requires the original Docker proxy and Compose layout, the nnG8 candidate tree with source fixtures and sync helpers, and the research-link QA fixtures. These were already absent in the imported snapshot. Keep those scenarios for cross-repository validation.
