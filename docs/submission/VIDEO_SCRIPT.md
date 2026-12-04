# Demo video narration script

Target length 2:50; the official rules ask for less than three minutes. The script is a plan. Record a segment only
when its condition holds on the recorded install, and replace or drop it otherwise. Never show a gated feature as
working, never show `.demo/demo-users.txt` or any password, use no third-party music or trademarks, and cut idle
waits without changing what the screen reports.

| Time | Screen | Narration | Record only if |
|---|---|---|---|
| 0:00–0:20 | Synthetic ledger and settlement export. | “The finance team already has a ledger and a daily settlement process. RelayForge adds an AI integration layer around those systems. This release demonstrates the integration in deterministic Shadow mode.” | Use synthetic data. |
| 0:20–0:45 | Sign in, open Forge Registry and show the provisioned SQL connector and READ capability. | “This database account can select from one approved view. The workflow also reads the settlement file. The application keeps those inputs in the demo workspace.” | The connector and scoped capability are present. Cut past password entry. |
| 0:45–1:15 | Open the published workflow and its completed Shadow run. Show Mission Control and the timeline. | “Temporal runs the candidate against the same synthetic inputs used by the independent baseline. The run stays in Shadow mode and leaves the source records alone.” | Use a real completed run. |
| 1:15–1:55 | Open the comparison report and Context Inspector. | “The stored report lists what agreed and what differed. Here are the exact inputs and their hashes. Agreement compares two outputs. A business correctness verdict requires independent expected results.” | Show the values and verdict actually persisted. |
| 1:55–2:25 | Open Evaluation Lab, Governance Center and Audit. | “The evaluation keeps its own outcome. Here it is INCONCLUSIVE, because the privacy, tenant and dispatch gates have no measurement attached in the demo, and unmeasured never passes. No activation exists. This L1 profile supports Shadow and Dry Run, and the server blocks activation publication and live execution. The demo makes no model call.” | Show the controls and records available on this install. |
| 2:25–2:50 | Show the Kiro specifications, steering and testing hooks. | “Kiro specifications defined the profile and trust boundaries. We used the steering and test hooks to check what the integration actually did.” | Show tracked files from the recorded candidate. |

Before publishing: watch the cut end to end, confirm every number on screen came from the recorded install, and
check the length is under three minutes.
