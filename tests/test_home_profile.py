import json
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit

import pytest

from habiwise import pdok
from habiwise.home import Coordinates, DutchAddress
from habiwise.resolve_home import main
from habiwise.startup import ConfigurationError, discover_from_config, load_home_profile

HOME = '[home]\ncountry_code = " nl "\ntimezone = "Europe/Amsterdam"\n'
ADDRESS = '[home.address]\npostal_code = " 1234 zx "\nhouse_number = 27\n'
SUFFIXES = 'house_letter = "a"\nhouse_number_addition = "bis"\n'
DOCUMENT = {
    "type": "adres",
    "bron": "BAG",
    "postcode": "1234ZX",
    "huisnummer": 27,
    "huisletter": "A",
    "huisnummertoevoeging": "BIS",
    "weergavenaam": "Voorbeeldkade 27A-BIS, 1234ZX Fictiestad",
    "straatnaam": "Voorbeeldkade",
    "woonplaatsnaam": "Fictiestad",
    "gemeentenaam": "Voorbeeldgemeente",
    "provincienaam": "Voorbeeldprovincie",
    "centroide_ll": "POINT(5.1 52.3)",
    "nummeraanduiding_id": "0000200000000001",
    "adresseerbaarobject_id": "0000010000000002",
}


def config(tmp_path: Path, contents: str) -> Path:
    path = tmp_path / "household.local.toml"
    path.write_text(contents, encoding="utf-8")
    return path


def test_optional_home_and_coordinates(tmp_path: Path) -> None:
    for content in ("", "integrations = []"):
        assert load_home_profile(config(tmp_path, content)) is None
    path = config(
        tmp_path, HOME + "[home.coordinates]\nlatitude = 90\nlongitude = -180\n"
    )
    profile = load_home_profile(path)
    assert profile is not None
    assert profile.country_code == "NL"
    assert profile.timezone.key == "Europe/Amsterdam"
    assert profile.address is None
    assert profile.coordinates == Coordinates(90, -180)
    assert profile.coordinate_source == "manual"
    assert not discover_from_config(path).capabilities


def test_foreign_address_is_local_only(tmp_path: Path) -> None:
    path = config(
        tmp_path,
        HOME.replace(" nl ", "ca")
        + '[home.address]\npostal_code = "a1b 2c3"\naddress_line = "Unit C, Sample Way"\n',
    )
    profile = load_home_profile(path)
    assert profile is not None and profile.address is not None
    assert profile.address.postal_code == "a1b 2c3"
    assert main([str(path)]) == 2


@pytest.mark.parametrize(
    ("contents", "field"),
    [
        (HOME.replace("Europe/Amsterdam", "Private/Unknown"), "timezone"),
        (HOME.replace("Europe/Amsterdam", "../UTC"), "timezone"),
        (HOME + ADDRESS.replace("1234 zx", "0000 zx"), "postal_code"),
        (HOME + ADDRESS.replace("27", "true"), "house_number"),
        (HOME + ADDRESS.replace("27", "0"), "house_number"),
        (HOME + ADDRESS + 'house_letter = "AB"\n', "house_letter"),
        (HOME + "[home.coordinates]\nlatitude = 91\nlongitude = 1", "latitude"),
        (HOME + "[home.coordinates]\nlatitude = 0\nlongitude = -181", "longitude"),
        (HOME + "[home.coordinates]\nlatitude = nan\nlongitude = 1", "latitude"),
        (HOME + "[home.coordinates]\nlatitude = 0", "longitude"),
    ],
)
def test_invalid_profile_is_redacted(tmp_path: Path, contents: str, field: str) -> None:
    with pytest.raises(ConfigurationError, match=field) as error:
        discover_from_config(config(tmp_path, contents))
    assert "Private/Unknown" not in str(error.value)


def test_dutch_address_normalization(tmp_path: Path) -> None:
    profile = load_home_profile(config(tmp_path, HOME + ADDRESS + SUFFIXES))
    assert profile is not None
    assert profile.address == DutchAddress("1234ZX", 27, "A", "BIS")


def mock_pdok(
    monkeypatch: pytest.MonkeyPatch,
    docs: list[dict[str, object]],
    *,
    count: int | None = None,
    during_request: Callable[[], None] | None = None,
) -> list[dict[str, list[str]]]:
    requests: list[dict[str, list[str]]] = []

    def open_url(url: str, *, timeout: float) -> BytesIO:
        parts = urlsplit(url)
        assert parts.hostname == "api.pdok.nl"
        assert parts.path == "/bzk/locatieserver/search/v3_1/free"
        assert 0 < timeout <= 10
        query = parse_qs(parts.query)
        requests.append(query)
        if during_request is not None:
            during_request()
        start = int(query["start"][0])
        rows = int(query["rows"][0])
        payload = {
            "response": {
                "numFound": len(docs) if count is None else count,
                "numFoundExact": True,
                "start": start,
                "docs": docs[start : start + rows],
            }
        }
        return BytesIO(json.dumps(payload).encode())

    monkeypatch.setattr(pdok, "urlopen", open_url)
    return requests


def test_resolve_and_reuse_profile_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = config(tmp_path, HOME + ADDRESS + SUFFIXES)
    requests = mock_pdok(monkeypatch, [DOCUMENT | {"huisletter": "B"}, DOCUMENT])
    assert main([str(path)]) == 0
    assert len(requests) == 1
    assert requests[0]["q"] == ["postcode:1234ZX AND huisnummer:27"]
    assert requests[0]["fq"] == ["type:adres AND bron:BAG"]
    assert "BIS" not in str(requests[0])
    output = capsys.readouterr()
    assert "saved" in output.out.lower()
    assert "Voorbeeldkade" not in output.out

    profile = load_home_profile(path)
    assert len(requests) == 1
    assert profile is not None and profile.resolution is not None
    resolved = profile.resolution
    assert resolved.canonical_address == DOCUMENT["weergavenaam"]
    assert resolved.street_name == DOCUMENT["straatnaam"]
    assert resolved.locality == DOCUMENT["woonplaatsnaam"]
    assert resolved.municipality == DOCUMENT["gemeentenaam"]
    assert resolved.province == DOCUMENT["provincienaam"]
    assert resolved.bag_number_designation_id == "0000200000000001"
    assert resolved.bag_addressable_object_id == "0000010000000002"
    assert resolved.validated_at.utcoffset() is not None
    assert resolved.data_source == "PDOK Locatieserver (BAG)"
    assert profile.coordinates == Coordinates(52.3, 5.1)
    assert profile.coordinate_source == "resolved"

    config(
        tmp_path,
        HOME + "[home.coordinates]\nlatitude = 0\nlongitude = 0\n" + ADDRESS + SUFFIXES,
    )
    manual = load_home_profile(path)
    assert manual is not None and manual.resolution == resolved
    assert manual.coordinates == Coordinates(0, 0)
    assert manual.coordinate_source == "manual"

    def offline(*args: object, **kwargs: object) -> None:
        raise URLError("Private provider exception")

    monkeypatch.setattr(pdok, "urlopen", offline)
    assert main([str(path)]) == 1
    error = capsys.readouterr().err
    assert "unavailable" in error.lower()
    assert "Private" not in error
    assert load_home_profile(path) == manual

    config(tmp_path, HOME + ADDRESS + SUFFIXES.replace("bis", "ter"))
    changed = load_home_profile(path)
    assert changed is not None
    assert changed.resolution is None and changed.coordinates is None

    mock_pdok(monkeypatch, [DOCUMENT | {"huisnummertoevoeging": "TER"}])
    assert main([str(path)]) == 0
    revalidated = load_home_profile(path)
    assert revalidated is not None and revalidated.resolution is not None


@pytest.mark.parametrize(
    ("docs", "error"),
    [
        ([], pdok.NoMatch),
        ([DOCUMENT | {"huisnummer": 28}], pdok.NoMatch),
        ([DOCUMENT | {"huisletter": "B"}], pdok.NoMatch),
        ([DOCUMENT | {"huisnummertoevoeging": "A"}], pdok.NoMatch),
        ([DOCUMENT, DOCUMENT], pdok.AmbiguousAddress),
        ([DOCUMENT | {"huisnummer": "27"}], pdok.MalformedResponse),
        ([DOCUMENT | {"centroide_ll": "POINT(181 0)"}], pdok.MalformedResponse),
        ([DOCUMENT | {"nummeraanduiding_id": 123}], pdok.MalformedResponse),
    ],
)
def test_pdok_match_errors(
    monkeypatch: pytest.MonkeyPatch,
    docs: list[dict[str, object]],
    error: type[Exception],
) -> None:
    mock_pdok(monkeypatch, docs)
    with pytest.raises(error):
        pdok.resolve_address(DutchAddress("1234ZX", 27, "A", "BIS"))


def test_pdok_scans_past_first_page(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = mock_pdok(
        monkeypatch, [DOCUMENT] + [DOCUMENT | {"huisletter": "B"}] * 49 + [DOCUMENT]
    )
    with pytest.raises(pdok.AmbiguousAddress):
        pdok.resolve_address(DutchAddress("1234ZX", 27, "A", "BIS"))
    assert [query["start"] for query in requests] == [["0"], ["50"]]


def test_pdok_does_not_infer_missing_enrichment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_pdok(
        monkeypatch,
        [
            DOCUMENT,
            {"type": "adres", "bron": "BAG", "postcode": "1234ZX", "huisnummer": 27},
        ],
    )
    resolved = pdok.resolve_address(DutchAddress("1234ZX", 27))
    assert resolved.canonical_address is None
    assert resolved.coordinates is None
    assert resolved.bag_number_designation_id is None


def test_pdok_rejects_truncated_results(monkeypatch: pytest.MonkeyPatch) -> None:
    mock_pdok(monkeypatch, [DOCUMENT], count=2)
    with pytest.raises(pdok.MalformedResponse):
        pdok.resolve_address(DutchAddress("1234ZX", 27, "A", "BIS"))


def test_corrupt_local_resolution_is_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = config(tmp_path, HOME + ADDRESS + SUFFIXES)
    mock_pdok(monkeypatch, [DOCUMENT])
    assert main([str(path)]) == 0
    sidecar = path.with_name(f"{path.name}.home.local.json")
    sidecar.write_text("{", encoding="utf-8")
    profile = load_home_profile(path)
    assert profile is not None and profile.resolution is None
    assert main([str(path)]) == 0
    profile = load_home_profile(path)
    assert profile is not None and profile.resolution is not None


def test_address_edit_during_lookup_does_not_save_outdated_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = config(tmp_path, HOME + ADDRESS + SUFFIXES)

    def change_address() -> None:
        config(tmp_path, HOME + ADDRESS.replace("27", "28") + SUFFIXES)

    mock_pdok(monkeypatch, [DOCUMENT], during_request=change_address)
    assert main([str(path)]) == 2
    assert not list(tmp_path.glob("*.local.json"))
