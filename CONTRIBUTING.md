# Contributing

Keep changes focused and write code and documentation in English. Follow the [principles](docs/principles.md),
[architecture charter](docs/architecture.md) and
[documentation policy](AGENTS.md#documentation-policy). External code contributions
require agreement on contribution and relicensing terms before acceptance.

## Development workflow

Agree on scope and acceptance criteria with the maintainer before starting.
A [work package](AGENTS.md#development-work-packages) can cover related issues
on one focused branch with logical commits and one PR. Each issue keeps its
own acceptance criteria and status.

Validate locally and coordinate maintainer platform or live validation when
relevant. Normally open the PR when the work is complete or nearly complete.
Report each issue's status and use closing references only for completed
issues. Follow the [PR lifecycle](AGENTS.md#pull-request-lifecycle) for final
CI and security checks, review, maintainer-authorized squash merge and
post-merge verification. Track actionable deferrals in GitHub using the
[technical debt policy](AGENTS.md#technical-debt-registration).

Write a failing test first for behavior changes and use deterministic fakes
for devices or external services.

## Development checks

Follow [Getting started](docs/getting-started.md) to install the locked
development tools. Run the relevant checks from the repository root before
requesting review. For code changes, use the same checks as CI. For docs-only
changes, check the diff, links and documentation consistency.

```sh
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy
uv run --locked pytest
```

## Versioning and backwards compatibility

Use SemVer for documented public contracts. During the initial (0.x) series,
prefer additive changes and document deprecations and planned breaking changes
before release. Avoid silently changing the meaning of public fields or
removing them. Test compatibility before release. When persisted data or
configuration formats change, document and test migrations. Version schemas
and models independently when useful.
