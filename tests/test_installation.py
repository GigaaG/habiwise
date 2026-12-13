from importlib.metadata import distribution

import habiwise


def test_installed_distribution_exposes_habiwise_package() -> None:
    assert habiwise.__package__ == distribution("habiwise").metadata["Name"]
