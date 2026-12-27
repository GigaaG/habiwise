# Habiwise agent instructions

Read the assigned issues and only the relevant files. These rules apply throughout the repository. The product direction, principles and architecture are in [docs/vision.md](docs/vision.md), [docs/principles.md](docs/principles.md) and [docs/architecture.md). Read the relevant sections before architectural changes.

## Working agreement

- Use English for code, comments, commits, issues and docs; initial UI locales are English and Dutch.
- Build for one, design for many. Fun is a feature.
- Implement only the agreed acceptance criteria. No speculative dependencies, frameworks, adapters, directories or unrelated refactors.
- Keep changes small, cohesive and vendor-neutral. Follow hexagonal boundaries; vendor details belong in adapters. Expose configured capabilities only, and represent unavailable data honestly.
- Use pragmatic TDD for behavioral changes: failing test, minimal implementation, refactor. Never weaken or delete valid tests to make a change pass. Use deterministic fakes; do not operate real devices or external accounts in tests.
- Prefer meaningful behavioral coverage over test count. Reuse existing fixtures and parameterize equivalent scenarios. Avoid redundant tests, but preserve distinct behavioral guarantees and regression coverage. Never remove valid tests merely to reduce suite size.
- Protect secrets and personal data. Never commit credentials, private configuration, household telemetry or identifiable research data. Treat external data as untrusted. No safety bypasses or unauthorized physical actions.
- Preserve documented public contracts; test compatibility and migrations, document breaking changes. Update relevant documentation with behavior changes.
- Respect the existing license and third-party terms. Do not introduce incompatible dependencies or claim OSI-approved open source.

## External data access

- Respect provider usage conditions and rate limits. Poll only as often as the source publishes meaningful new data. Default regular observation polling to once every five minutes or slower.
- Prefer batching, shared caching and event-driven notifications where supported. Avoid redundant historical downloads and use bounded backoff for recurring integrations.
- Never commit, print or log credentials. Keep live API tests explicit and opt-in.

## Pre-release contracts

Follow [Evolve before release. Migrate after release.](docs/principles.md).
Before a contract is explicitly stable, evolve the initial schema, configuration
or internal contract directly and document any breaking changes. Recreate test
fixtures and initialize fresh development databases at separate paths where
needed. Reject incompatible files safely and leave existing data intact.
Keep the initial version number as its design evolves. Compatibility layers,
migrations and historical development format support need evidence of a concrete
need and maintainer approval. For stable contracts, assess compatibility, version
incompatible changes and test any required transition or migration.

## Documentation policy

- Prefer authoritative, primary sources for domain rules, standards and external API contracts. Treat third-party examples as exploratory evidence, not normative specifications. Explicitly document assumptions and unverified behavior.
- Keep [README.md](README.md) a short, warm front page for a first-time visitor: what Habiwise does in everyday words, how to try it, where it is heading and how to join in. No status tables or technical detail.
- With every pull request, check the documentation and update what the change makes outdated, in the same pull request: the README front page (its claims, hero illustration and screenshot), the [system overview](docs/system-overview.md) (every box and arrow of its picture and its code table), the [feature guide](docs/features.md) including its status table, getting-started instructions, validation status, the CHANGELOG and any guide the change touches. Do this before the pull request is ready, judged against `main` plus the change. After editing the overview picture, run `scripts/build_system_overview.py`, and always refresh its "As of" line with the pull request number and date, even when nothing else changed.
- Put full descriptions, limits and validation detail in `docs/features.md` or a dedicated guide, never only in the README. The README and the overview show what is on `main`; label illustrations as illustrations.
- Verify that README.md, CHANGELOG.md and relevant guides consistently describe actual feature availability, validation status and known limitations.
- During final validation, report which documentation was checked and changed, and whether the README was updated; if not, briefly explain why.
- Clearly distinguish implemented functionality from planned functionality. Never present illustrative screenshots or planned functionality as implemented features.
- Document integration-specific setup, configuration, supported capabilities, data sources and limitations in `docs/integrations/`.
- Update [architecture documentation](docs/architecture.md) only when architectural boundaries, contracts or significant design decisions change.
- Record meaningful changes in the [Unreleased section of CHANGELOG.md](CHANGELOG.md#unreleased).
- Avoid duplication across documentation files. Link to the authoritative guide and preserve useful content by relocating it when its original location no longer fits.
- Write technical documentation in English and use fictional example data only.

## Development work packages

A GitHub issue defines an individually scoped problem, feature or improvement. A development work package coordinates one or more issues under one assignment, task number, implementation session and dedicated branch. Git commits are logical, reviewable steps. A pull request (PR) delivers the coherent package through one coordinated validation and merge cycle.

The maintainer and architecture assistant agree on package scope before implementation. Each issue keeps its own scope, acceptance criteria, priority and roadmap identity. Agents implement the agreed scope and seek approval for scope changes.

Group small issues when shared context, modules, dependencies or regression coverage reduce repeated setup, implementation, testing or CI work and the changes can be reviewed and released together. Examples include related CLI or documentation changes, test infrastructure and regressions, archive query improvements or closely related adapter corrections. Keep packages small enough for reliable context, meaningful review and safe rollback. Give major architectural decisions, substantial independent features, high-risk changes, urgent security fixes, uncertain research and changes needing independent release or rollback their own packages.

Use separate logical commits for independently reviewable changes where practical and reference the corresponding issues. These commits support review and traceability before squash merge. If an issue is blocked, report the blocker and assess whether completed work can be separated safely. State each issue's acceptance status in the PR and final report. Use GitHub closing references only for issues whose acceptance criteria are fully satisfied.

### Task numbering

Give each new standalone work package the next sequential task number. A single number covers all included issues. GitHub issue numbers are independent identifiers. Use letter suffixes for corrections, reviews and additional validation rounds. A suffix needs a new issue only when it represents independent work.

- Task 016 — Local Observation Archive (issue #42)
- Task 016A — Archive Validation & Refinement (additional work on #42)
- Task 017 — Engineering Workflow & Technical Debt Management (issue #48)

## Efficient execution

Give the implementation agent one coherent prompt covering the package and each issue's acceptance criteria. Read shared architecture and repository conventions once where practical and reuse that context. Inspect targeted files and existing conventions first. Avoid repeated whole-repository scans and restatements of long documents. Use focused tool calls and concise reports that state actual results and failures.

Continue the same session for corrections, reviews and validation while its context remains reliable. Start a new session for independent review, unreliable or excessively large context, a substantially different domain or a justified change of model or reasoning configuration. Correctness, independent review and security verification take precedence over token savings.

Use existing project commands when available. The initial proposed toolchain is Python, uv, pytest, Ruff and mypy. Verify configuration before use and introduce only what the assignment needs. Avoid repeated blind attempts. If blocked by a consequential missing requirement, stop and describe the decision needed.

## Pull request lifecycle

1. Agree on the work package, included issues and acceptance criteria.
2. Use a focused feature or maintenance branch from an appropriate validated base. Work on the assigned branch. During initial setup, use `chore/project-foundation` and preserve existing changes. Avoid destructive Git operations and preserve concurrent work.
3. Give the agent one coherent implementation assignment.
4. Implement and iterate with logical commits. Multiple commits and fast-forward branch pushes belong on the feature branch before any PR exists.
5. Run focused local checks during development.
6. Run the relevant full local checks and review the implementation. Match local validation to the change, including documentation checks for docs-only work.
7. The maintainer performs the relevant functional, visual and live smoke tests on the feature branch before a PR is created. Provide exact instructions for them.
8. Open a PR only with explicit maintainer authorization, after those tests. Open one early only with explicit approval, for example for collaboration, a specific review or security validation. Avoid drafts that merely host ongoing development and use the same PR for corrections.
9. Require all applicable GitHub CI and security checks, including required CodeQL checks, to pass on the final PR head. Regular CI runs on PRs and pushes to main. Check separately managed security workflows on their own terms. Never disable, bypass or weaken required checks to reduce executions.
10. Resolve review threads and address material findings.
11. Merging requires separate explicit maintainer authorization, which opening the PR does not imply. Squash merge only with it. Direct pushes to main, publishing releases and deploying also require explicit maintainer authorization.
12. Verify the merged main commit, linked issue closure and post-merge checks.

## Technical debt registration

Record concrete deferred findings in GitHub and search for related issues first. Assess material security or correctness findings and resolve them before merge when necessary. Address missing critical regression coverage in the current package. Create a focused follow-up for independent, non-blocking improvements and update an existing issue when it already covers the work. Reserve debt issues for findings with a concrete engineering rationale. Minor stylistic observations, speculative optimizations without demonstrated need and future features deliberately left unimplemented generally need no debt issue.

Describe the concrete problem, evidence or originating task, measurements or reproduction details when available, reason for deferral, proposed scope and acceptance criteria where practical, relevant dependencies and suggested area, priority, effort and parent initiative.

Every final implementation or review report must identify resolved findings, actionable deferrals with verified existing or new GitHub issue references, and findings needing no further action where relevant. If permissions or connectivity prevent registration, report the limitation and provide enough detail for the maintainer to file the issue.

Use GitHub as the authoritative source for issue scope and status. When proposing a future package, consider shared context, modules and dependencies, combined effort, validation overlap, risk, reviewability, roadmap priorities and blockers. Proposed combinations require maintainer approval. Balance debt and product work using evidence, actual user needs and engineering risk. Recording debt preserves the option to defer it until justified.

## Definition of done

Check acceptance per issue, report the relevant checks actually run and their results, verify documentation consistency and explicitly state whether a README update was needed. Review for secrets, unrelated edits and unapproved breaking changes. Summarize changed files, assumptions, remaining limitations and the disposition of findings under [Technical debt registration](#technical-debt-registration).
