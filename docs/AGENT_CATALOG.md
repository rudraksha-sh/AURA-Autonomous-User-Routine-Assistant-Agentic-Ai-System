# Agent catalog

| Agent | Inputs and outputs | Boundary |
| --- | --- | --- |
| Supervisor | Typed intent to graph route, scope checks and permission identifiers | Fixed, bounded paths; model content cannot issue grants |
| Context | Authenticated tenant and goal ID to owned goal plus bounded relevant retrieval | Retrieved content is untrusted input |
| Planner | Owned goal and typed requirements to schedule estimates or validated registered-tool dependency plans | Optional loopback Ollama proposal; deterministic supported fallback; server-side schema/scope checks |
| Scheduler | Proposal, working preferences and local reservations to schedule estimate | Capacity, deadlines, working hours and breaks |
| Memory | Explicit planning preferences plus sanitized execution feedback to inspect, correct, export and reset | No untrusted content becomes executable instruction or permission |
| Simulation | Existing what-if input to baseline, scenario and assumptions | Deterministic and read-only |
| Execution | Reviewed graph/grant to durable, approved local or configured provider actions | Registered tools, tenant-bound arguments, budgets and outbox claims |
| Verification | Task IDs or tool actions to owned observable evidence and artifact metadata | Distinguishes receipts from independent verification and unknown outcomes |
| Replanning | Prior owned plan, verified checkpoints and failure class to bounded recovery proposal | Preserves verified work; expanded scope requires new authorization |
| Intelligence | Schedule estimate to remaining minutes and feasibility flag | No predictive probabilities |

Agent functions can be called independently. Graph nodes adapt outputs into typed state. Search server logs or use the audit endpoint with the run UUID to inspect agent names, outcomes and timestamps.
