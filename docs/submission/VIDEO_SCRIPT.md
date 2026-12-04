# Demo video narration script

Target length 2:50; the official rules ask for less than three minutes. The script is a plan. Record a segment only
when its condition holds on the recorded install, and replace or drop it otherwise. Never show a gated feature as
working, never show `.demo/demo-users.txt` or any password, use no third-party music or trademarks, and cut idle
waits without changing what the screen reports.

| Time | Screen | Narration | Record only if |
|---|---|---|---|
| 0:00-0:20 | Synthetic ledger and settlement export, then the old reconciliation script's output. | “A finance team reconciles its ledger against daily settlement files with an old script. The script ignores currency, so some mismatches look matched. Replacing it is risky, and nobody lets a model write to the ledger. RelayForge adds an integration layer around it.” | Use synthetic data only. |
| 0:20-0:45 | Sign in, open Forge Registry and show the SQL connector and its READ capability. | “RelayForge connects with a read-only database role to one approved view, and reads the settlement file. The legacy system stays as it is.” | The connector and capability are present. Cut past password entry. |
| 0:45-1:15 | Overview card, then the completed Shadow run, Mission Control and the timeline. | “The workflow runs in Shadow mode next to the old process on the same inputs. Temporal makes the run durable. Nothing is written to the source systems.” | Use a real completed run. |
| 1:15-1:55 | Comparison report with a currency discrepancy, then Context Inspector. | “The report compares the new result with the legacy output and with independent expected results. Here are cases the legacy script passes and the currency check catches. Agreement with the old script is never counted as correct.” | Show the values and discrepancy actually persisted. |
| 1:55-2:25 | Evaluation Lab, Governance Center. | “The evaluation keeps its own outcome. Here it is INCONCLUSIVE, because several gates have no measurement in the demo, and unmeasured never passes. No activation exists, and the server refuses one without an independent dataset review. The demo makes no model call.” | Show the controls and records on this install. |
| 2:25-2:50 | Kiro specifications, steering, hooks and a review report in the repository. | “Kiro turned one handoff into specifications, steering rules and test hooks, and its fresh-context reviews found defects we then fixed. The product itself runs without Kiro.” | Show tracked files from the recorded candidate. |

Before publishing: watch the cut end to end, confirm every number on screen came from the recorded install, and
check the length is under three minutes.
