# Contributing

Use an issue to agree on scope before starting a change. Keep changes focused
and write code and documentation in English. Follow the [principles](docs/principles.md)
and [architecture charter](docs/architecture.md). External code contributions
require agreement on contribution and relicensing terms before acceptance.

Write a failing test first for behavior changes and use deterministic fakes
for devices or external services. Update affected documentation and the
[changelog](CHANGELOG.md) for user-visible changes. Run all [development
checks](README.md#development) before requesting review.

## Versioning and backwards compatibility

Use SemVer for documented public contracts. During the initial (0.x) series,
prefer additive changes and document deprecations and planned breaking changes
before release. When persisted data or configuration formats change, document
and test migrations. Keep schema versions independent when needed.
