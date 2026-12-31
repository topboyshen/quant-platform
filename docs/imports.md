# Imported systems and source revisions

[Project guide](../README.md) · [Research directories](../research/README.md) · [Retirement inventory](../app/deploy/DECOMMISSION-ROADMAP.md#2-inventory-and-status)

The table identifies the source of each import. Status notes reflect dated inventories.
Check the relevant host before making an operational change. For active application changes,
use [app/](../app/README.md).

| Module | Path | Source on nnG8 | Import mode | Import and inventory notes |
|---|---|---|---|---|
| market data | [`market-data/research-data`](../market-data/research-data/) | `~/research-data` (git fabed60) | history + deployed-tree overlay | active legacy source |
| governance | [Candidate policy](../market-data/research-data/policy/) | candidate-engine | policy and offline guards | generation and execution remain frozen |
| market data | [`market-data/qlib-scripts`](../market-data/qlib-scripts/) | `~/qlib/scripts` (non-git) | snapshot | active legacy |
| research | [`research/astock`](../research/astock/) | `~/AStock_AI_System` (topboyshen/AStock_AI_System 14e8216) | snapshot (history had gitleaks findings) | morning producer inactive in inventory |
| research | [`research/research-ledger`](../research/research-ledger/) | `/opt/research-ledger` (git 7255251) | history + overlay | frozen snapshot, active read-only source in inventory |
| research | [`research/research-system-phase2`](../research/research-system-phase2/) | `/opt/research-system-phase2` (git 8837c0a) | history | frozen snapshot, active read-only source in inventory |
| signals | [`signals/trading-radar`](../signals/trading-radar/) | `~/trading-radar` (topboyshen/trading-radar 679fd53) | snapshot (history had gitleaks findings) | partial retirement, see dated inventory |
| signals | [`signals/signal-bus`](../signals/signal-bus/) | `~/signal-bus` (topboyshen/signal-bus 2479057) | history | no active unit in 2026-11-25 scan |
| execution | [`execution/quantdinger`](../execution/quantdinger/) | `~/QuantDinger` (vendor: brokermr810/QuantDinger 3551b8e + local changes) | snapshot (vendor; history had findings) | retired runtime |
| reports | [`reports/daily-report-tracking`](../reports/daily-report-tracking/) | `~/releases/daily-report-tracking-release-20261109.2/candidate` | snapshot | frozen read-only source |
| ops | [`ops/dashboard`](../ops/dashboard/) | `~/ops/dashboard` (git 03a2c17) | history + overlay | path absent in the retirement inventory |
| ops | [`ops/opt/*`](../ops/opt/) | `/opt/{nng8-operations,quant-nng8-sync-writer,nng8-sync,qd-*}` | snapshot | active ops |
| ops | [`ops/nginx`](../ops/nginx/) | `/etc/nginx` (sanitized templates) | new | configuration templates |
| web | [`web/shell`](../web/shell/) | new unified entry shell | new | frozen |
| web | [`web/qd-frontend`](../web/qd-frontend/README.md) | QD Vue sources and offline regression tests (etf-named-triggers-20261106.1) | snapshot | retired runtime |
| web | [`web/workbench`](../web/workbench/) | `/opt/nng8-dashboard` static site | snapshot | path absent in the retirement inventory |

Excluded on import: secrets, `.env*`, keys/certs, databases, logs, data/,
runtime/, models, archives, node_modules, venvs, release evidence, files > 5 MB.
Original repositories have independent histories and deployments.
The upstream QuantDinger project, qlib and hermes-agent stay
external.

## Legacy research sources

The Phase2 source, protocol and tests are in [research-system-phase2](../research/research-system-phase2/).
For [Ledger](../research/research-ledger/), keep the later runtime health check and
alert receipt checks in this tree. The two local dashboard services still supply
the read-only import jobs. A source archive does not change their units, database
paths or backup policy.

The [candidate policy](../market-data/research-data/policy/EDGE_POLICY.md) is frozen.
Run `python -m unittest discover -s market-data/research-data/policy/tests` from the
repository root to check the policy and both guards. The scheduler operation and its
original receipt stay in the private source history. The offline checks never invoke
the scheduler or read a live account.

## Before editing or moving an import

- The [radar copy of QuantDinger](../signals/trading-radar/QuantDinger/) and the
  [execution copy](../execution/quantdinger/) came from different snapshots.
  Keep their distinct code, licenses and attribution files together in each tree.
  Both sets of guides use [one copy of the identical screenshots](../signals/trading-radar/QuantDinger/docs/screenshots/).
  When reading the execution snapshot outside this repository, keep that path alongside it for the images to render.
- Read the local instructions in [trading-radar](../signals/trading-radar/AGENTS.md) and
  [astock](../research/astock/AGENTS.md) before working there.
- The [archive policy](../archive/README.md) documents retirement evidence and path retention.
  The [research guide](../research/README.md) identifies the four dated directories required by application readers.
