# Engineering principles

These principles guide decisions rather than mandate speculative infrastructure.

| Principle | Practice |
| --- | --- |
| Build for one, design for many | Solve a real use case; keep location, devices and providers configurable. |
| Fun is a feature | Make room for experiments, learning and enjoyable experiences. |
| Local first | Process and store locally where feasible; make external dependencies explicit. |
| Privacy and security by design | Minimize data, default sharing off, apply least privilege and protect secrets. |
| Hexagonal architecture | Keep domain and application logic independent of delivery, persistence and vendor implementations. |
| Capability driven | Offer behavior based on configured, supported capabilities; report unavailable configured devices. |
| Vendor independence | Translate vendor-specific details at adapter boundaries. |
| International by design | Use explicit units, currencies, time zones and locale-aware presentation. English code/docs; English and Dutch UI initially. |
| Pragmatic TDD | Define observable behavior, write a failing test, implement the smallest solution, then refactor. Use appropriate checks for docs and exploratory work. |
| YAGNI beyond code | Defer speculative abstractions, integrations, infrastructure, labels and administration until needed. |
| KISS and SOLID | Prefer cohesive, testable components and simple composition over premature frameworks. |
| Explainability | Provide reasons, assumptions and uncertainty for recommendations. |
| Graceful degradation | Isolate adapter failures; handle stale and missing data explicitly. |
| Simulation first | Test physical actions using fakes or simulators before controlled real-device tests. |
| Evolve before release. Migrate after release. | Evolve pre-release schemas, internal contracts and configuration directly. Once a contract is explicitly stable, evaluate compatibility and provide a tested transition for incompatible changes where necessary. |
| Open science | Compare against baselines, preserve forecast issue times, avoid leakage and report reproducible results, including unfavorable ones. |
| Native experience | Follow platform conventions, accessibility and consistent semantic design. |
| Documentation matters | Update affected docs with behavior changes and verify them at release. |
| Token efficiency | Keep tasks bounded, instructions concise and deterministic checks automated. |

## Proportional engineering

Habiwise is a personal home intelligence project, not an enterprise-critical transaction platform.

- Prioritize visible household value, learning and enjoyment.
- Match engineering effort, testing and review depth to actual risk.
- Prefer the smallest useful implementation over theoretical completeness.
- Reuse existing infrastructure when beneficial, but do not require it universally.
- Escalate scope growth before implementation, rather than automatically expanding acceptance criteria.
- Block integration only for material defects, safety or security risks, or unmet agreed requirements.
- Defer speculative improvements until a concrete use case justifies them.
- Once the agreed functionality works reliably enough, move on.

Build for one, design for many. Fun is a feature. Progress is a feature too.

## Resolving trade-offs

Safety, privacy, correctness and agreed public contracts outrank convenience or token savings. Prefer the least complex solution that satisfies the acceptance criteria. Record consequential architectural decisions briefly when they arise. Do not introduce layers merely to satisfy terminology. If a principle cannot reasonably be met, explain the trade-off in the pull request rather than silently ignoring it.

Document justified breaking development changes and preserve existing data until its owner chooses what to do with it. Evidence of valuable data or an existing external consumer can justify pre-release compatibility work with maintainer approval. See the [pre-release engineering guidance](../AGENTS.md#pre-release-contracts).
