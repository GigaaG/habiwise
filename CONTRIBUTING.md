# Contributing

Use an issue to agree on scope before starting a change. Keep changes focused
and write code and documentation in English. Follow the [principles](docs/principles.md),
[architecture charter](docs/architecture.md) and
[documentation policy](AGENTS.md#documentation-policy). External code contributions
require agreement on contribution and relicensing terms before acceptance.

Write a failing test first for behavior changes and use deterministic fakes
for devices or external services.

## Development checks

Follow [Getting started](docs/getting-started.md) to install the locked
development tools. Run the same checks as CI from the repository root before
requesting review.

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
