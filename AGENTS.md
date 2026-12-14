# Habiwise agent instructions

Read the assigned issue and only the relevant files. These rules apply throughout the repository. The product direction, principles and architecture are in [docs/vision.md](docs/vision.md), [docs/principles.md](docs/principles.md) and [docs/architecture.md). Read the relevant sections before architectural changes.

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

## Documentation policy

- Prefer authoritative, primary sources for domain rules, standards and external API contracts. Treat third-party examples as exploratory evidence, not normative specifications. Explicitly document assumptions and unverified behavior.
- Keep [README.md](README.md) product-focused, concise and visually engaging.
- Every change that introduces, removes or materially changes user-facing functionality MUST update the README's current feature overview in the same pull request. Update getting-started instructions and material validation status when they change.
- Keep technical implementation details in dedicated guides and link to them from the README.
- Verify that README.md, CHANGELOG.md and relevant guides consistently describe actual feature availability, validation status and known limitations.
- During final validation, explicitly report whether the README was updated; if not, briefly explain why.
- Clearly distinguish implemented functionality from planned functionality. Never present illustrative screenshots or planned functionality as implemented features.
- Document integration-specific setup, configuration, supported capabilities, data sources and limitations in `docs/integrations/`.
- Update [architecture documentation](docs/architecture.md) only when architectural boundaries, contracts or significant design decisions change.
- Record meaningful changes in the [Unreleased section of CHANGELOG.md](CHANGELOG.md#unreleased).
- Avoid duplication across documentation files. Link to the authoritative guide and preserve useful content by relocating it when its original location no longer fits.
- Write technical documentation in English and use fictional example data only.

## Efficient execution

Inspect targeted files and existing conventions first; do not repeatedly scan the entire repository or restate long documents. Use local tools for formatting, tests and static checks. Run focused checks during iteration and the relevant full suite before handoff. Keep output concise, report actual failures and avoid repeated blind attempts. If blocked by a consequential missing requirement, stop and describe the decision needed rather than inventing it.

Use existing project commands when available. The initial proposed toolchain is Python, uv, pytest, Ruff and mypy; do not assume configuration exists until verified. Introduce only what the assigned task needs.

Work on the assigned branch. Never push to main, merge a PR, publish a release or deploy without explicit maintainer authorization. During initial setup, use `chore/project-foundation` and preserve existing changes. Avoid destructive Git operations. Keep logical commits and do not overwrite concurrent work.

## Definition of done

Acceptance criteria met; relevant tests and checks run with results reported; documentation consistency and README update requirement explicitly checked; no secrets, unrelated edits or unapproved breaking changes. Summarize changed files, validation commands/results, assumptions, remaining limitations and any follow-up required. Do not claim checks passed if they were not run.
