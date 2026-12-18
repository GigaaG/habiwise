import copy
from pathlib import Path
from typing import Any

import pytest

from habiwise.solar_installation import (
    Mounting,
    Provenance,
    load_installation,
    parse_installation,
)
from habiwise.startup import ConfigurationError

ROOT = Path(__file__).parent.parent


def _table() -> dict[str, Any]:
    return {
        "inverters": [{"id": "inv", "ac_rating_w": 3000}],
        "arrays": [
            {
                "id": "south",
                "inverter": "inv",
                "capacity_wp": 4000,
                "azimuth_deg": 180,
                "tilt_deg": 30,
            }
        ],
    }


def _change(**edits: Any) -> dict[str, Any]:
    table = _table()
    table["arrays"][0].update(edits)
    return table


def test_example_file_is_valid_and_documents_each_provenance() -> None:
    installation = load_installation(ROOT / "solar.example.toml")
    assert [array.id for array in installation.arrays] == [
        "roof-east",
        "roof-west",
        "balcony",
    ]
    east, _, balcony = installation.arrays
    assert (east.azimuth_deg.source, east.tilt_deg.source) == (
        Provenance.CONFIRMED,
        Provenance.ESTIMATED,
    )
    assert east.tilt_deg.basis == "typical pitched roof, not measured"
    assert balcony.azimuth_deg.source is Provenance.DERIVED
    assert balcony.tilt_deg.value == 90 and balcony.mounting is Mounting.OPEN_RACK
    # East and west share one inverter; the balcony has its own.
    assert installation.arrays_of(installation.inverters[0]) == installation.arrays[:2]
    assert installation.capacity_wp == 6280


def test_minimal_file_labels_every_default_as_assumed_never_confirmed() -> None:
    array = parse_installation(_table()).arrays[0]
    assert array.system_loss.source is Provenance.ASSUMED
    assert array.temperature_coefficient_per_k.source is Provenance.ASSUMED
    assert (array.mounting, array.mounting_source) == (
        Mounting.CLOSE_MOUNT,
        Provenance.ASSUMED,
    )
    assert array.capacity_wp.source is Provenance.CONFIRMED


@pytest.mark.parametrize("missing", ["capacity_wp", "azimuth_deg", "tilt_deg"])
def test_capacity_and_orientation_are_never_invented(missing: str) -> None:
    table = _table()
    del table["arrays"][0][missing]
    with pytest.raises(
        ConfigurationError, match=rf"arrays\[0\]\.{missing} is required"
    ):
        parse_installation(table)


@pytest.mark.parametrize(
    "edit",
    [
        {"capacity_wp": 0},
        {"capacity_wp": -5},
        {"capacity_wp": True},
        {"capacity_wp": "4000"},
        {"capacity_wp": float("nan")},
        {"capacity_wp": float("inf")},
        {"azimuth_deg": 360},
        {"azimuth_deg": -90},
        {"tilt_deg": 91},
        {"tilt_deg": -1},
        {"system_loss_fraction": 0.95},
        {"temperature_coefficient_per_k": 0.002},
        {"mounting": "balcony"},
        {"tilt_deg": {"value": 35}},
        {"tilt_deg": {"value": 35, "source": "assumed"}},
        {"tilt_deg": {"value": 35, "source": "guess"}},
        {"tilt_deg": {"value": 35, "source": "estimated", "basis": ""}},
        {"tilt_deg": {"value": 35, "source": "estimated", "colour": "red"}},
        {"colour": "blue"},
        {"inverter": "missing"},
        {"id": "Bad Id"},
        {"name": ""},
    ],
)
def test_invalid_or_ambiguous_values_are_rejected_without_echoing_them(
    edit: dict[str, Any],
) -> None:
    with pytest.raises(ConfigurationError) as error:
        parse_installation(_change(**edit))
    assert "arrays[0]" in str(error.value)
    for value in edit.values():
        if isinstance(value, str) and len(value) > 3:
            assert value not in str(error.value)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda t: t.pop("inverters"),
        lambda t: t.pop("arrays"),
        lambda t: t["arrays"].append(copy.deepcopy(t["arrays"][0])),
        lambda t: t["inverters"].append({"id": "idle", "ac_rating_w": 800}),
        lambda t: t["inverters"].append({"id": "inv", "ac_rating_w": 800}),
        lambda t: t["inverters"][0].update(ac_rating_w=0),
        lambda t: t["inverters"][0].update(efficiency=0.5),
        lambda t: t.update(site={"albedo": 1.5}),
        lambda t: t.update(site={"shade": 0.2}),
        lambda t: t.update(revision=0),
        lambda t: t.update(extra=1),
    ],
)
def test_structural_errors_are_rejected(mutate: Any) -> None:
    table = _table()
    mutate(table)
    with pytest.raises(ConfigurationError):
        parse_installation(table)


def test_user_confirmed_derived_and_estimated_values_keep_their_provenance() -> None:
    edit = {
        "azimuth_deg": {"value": 92.5, "source": "derived", "basis": "roof surface 3"},
        "tilt_deg": {"value": 35, "source": "estimated"},
        "capacity_wp": {"value": 4000, "source": "confirmed"},
        "mounting": {"value": "open_rack", "source": "estimated", "basis": "rack"},
    }
    array = parse_installation(_change(**edit)).arrays[0]
    assert (array.azimuth_deg.value, array.azimuth_deg.source) == (
        92.5,
        Provenance.DERIVED,
    )
    assert array.azimuth_deg.basis == "roof surface 3"
    assert (
        array.tilt_deg.source is Provenance.ESTIMATED and array.tilt_deg.basis is None
    )
    assert (array.mounting, array.mounting_source) == (
        Mounting.OPEN_RACK,
        Provenance.ESTIMATED,
    )


def test_correcting_a_derived_value_changes_the_installation_identity() -> None:
    derived = _change(azimuth_deg={"value": 92, "source": "derived"})
    corrected = _change(azimuth_deg={"value": 95, "source": "confirmed"})
    first, second = parse_installation(derived), parse_installation(corrected)
    assert first.fingerprint != second.fingerprint
    assert parse_installation(derived).fingerprint == first.fingerprint
    assert parse_installation({**_table(), "revision": 4}).revision == 4


def test_unreadable_and_malformed_files_are_reported_without_their_content(
    tmp_path: Path,
) -> None:
    with pytest.raises(ConfigurationError, match="Cannot read"):
        load_installation(tmp_path / "missing.toml")
    broken = tmp_path / "solar.local.toml"
    broken.write_text('capacity_wp = "secret-value\n', encoding="utf-8")
    with pytest.raises(
        ConfigurationError, match="Invalid solar installation TOML"
    ) as e:
        load_installation(broken)
    assert "secret" not in str(e.value)
    broken.write_bytes(b"\xff\xfe")
    with pytest.raises(ConfigurationError, match="UTF-8"):
        load_installation(broken)
