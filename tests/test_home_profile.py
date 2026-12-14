import json
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytest

from habiwise import pdok, startup
from habiwise.home import Coordinates, DutchAddress, InvalidAddress
from habiwise.resolve_home import main
from habiwise.startup import ConfigurationError, discover_from_config, load_home_profile

HOME = '[home]\ncountry_code = " nl "\ntimezone = "Europe/Amsterdam"\n'
ADDRESS = '[home.address]\npostal_code = " 1234 zx "\nhouse_number = 27\n'
SUFFIXES = 'house_letter = "A"\nhouse_number_addition = "BIS"\n'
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
        (HOME + ADDRESS.replace("27", "100000"), "house_number"),
        (HOME + ADDRESS + 'house_letter = "AB"\n', "house_letter"),
        (HOME + ADDRESS + 'house_number_addition = "A-1"\n', "house_number_addition"),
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


@pytest.mark.parametrize(
    ("timezone_name", "has_data", "message"),
    [
        ("Private/Unknown", True, "home.timezone must be an IANA timezone."),
        ("Europe/Amsterdam", False, "IANA timezone data is unavailable."),
    ],
)
def test_timezone_error_is_redacted_at_cli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    timezone_name: str,
    has_data: bool,
    message: str,
) -> None:
    path = config(tmp_path, HOME.replace("Europe/Amsterdam", timezone_name) + ADDRESS)
    requests = mock_pdok(monkeypatch, [])
    if not has_data:
        loader = Mock(spec=ZoneInfo, side_effect=ZoneInfoNotFoundError(timezone_name))
        loader.no_cache.side_effect = ZoneInfoNotFoundError("Etc/UTC")
        monkeypatch.setattr(startup, "ZoneInfo", loader)

    assert main([str(path)]) == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == f"Configuration error: {message}\n"
    assert not requests


def test_dutch_address_normalization(tmp_path: Path) -> None:
    suffixes = 'house_letter = "a"\nhouse_number_addition = "biS"\n'
    profile = load_home_profile(config(tmp_path, HOME + ADDRESS + suffixes))
    assert profile is not None
    assert profile.address == DutchAddress("1234ZX", 27, "a", "biS")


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

    monkeypatch.setattr(pdok._OPENER, "open", open_url)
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

    monkeypatch.setattr(pdok._OPENER, "open", offline)
    assert main([str(path)]) == 1
    error = capsys.readouterr().err
    assert "unavailable" in error.lower()
    assert "Private" not in error
    assert load_home_profile(path) == manual

    config(tmp_path, HOME + ADDRESS + SUFFIXES.replace("BIS", "TER"))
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
        ([DOCUMENT | {"huisletter": "a"}], pdok.NoMatch),
        ([DOCUMENT | {"huisnummertoevoeging": "bis"}], pdok.NoMatch),
        ([DOCUMENT | {"huisnummertoevoeging": "A"}], pdok.NoMatch),
        ([DOCUMENT, DOCUMENT], pdok.AmbiguousAddress),
        ([DOCUMENT | {"huisnummer": "27"}], pdok.MalformedResponse),
        ([DOCUMENT | {"huisnummer": 100000}], pdok.MalformedResponse),
        ([DOCUMENT | {"huisletter": " A"}], pdok.MalformedResponse),
        ([DOCUMENT | {"huisnummertoevoeging": "A-1"}], pdok.MalformedResponse),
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


def test_cache_replacement_failure_preserves_previous_resolution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = config(tmp_path, HOME + ADDRESS + SUFFIXES)
    mock_pdok(monkeypatch, [DOCUMENT])
    assert main([str(path)]) == 0
    capsys.readouterr()
    profile = load_home_profile(path)
    assert profile is not None and profile.resolution is not None
    sidecar = path.with_name(f"{path.name}.home.local.json")
    saved = sidecar.read_bytes()
    attempted: list[Path] = []

    def reject_replace(source: Path, target: Path) -> Path:
        assert target == sidecar
        assert source.parent == sidecar.parent and source != sidecar
        assert source.is_file()
        attempted.append(source)
        raise PermissionError(f"private details from {source}: 1234ZX")

    mock_pdok(monkeypatch, [DOCUMENT | {"centroide_ll": "POINT(5.2 52.4)"}])
    monkeypatch.setattr(Path, "replace", reject_replace)

    assert main([str(path)]) == 1

    output = capsys.readouterr()
    assert output.out == ""
    assert (
        output.err
        == "Cannot save the resolved address. Check local file permissions.\n"
    )
    (temporary,) = attempted
    assert not temporary.exists()
    assert sidecar.read_bytes() == saved
    assert load_home_profile(path) == profile


@pytest.mark.parametrize("number", [1, 99999])
def test_valid_bag_house_numbers(number: int) -> None:
    assert DutchAddress.parse("1234ZX", number).house_number == number


@pytest.mark.parametrize("number", [0, -1, 100000, True, False, 1.0, 1.5, "1"])
def test_invalid_bag_house_numbers(number: object) -> None:
    with pytest.raises(InvalidAddress, match=r"home.address.house_number\b"):
        DutchAddress.parse("1234ZX", number)


@pytest.mark.parametrize(
    "addition", ["BIS", "bis", "II", "HS", "1", "12", "1ET", "A123"]
)
def test_valid_bag_additions_preserve_case(addition: str) -> None:
    assert DutchAddress.parse("1234ZX", 27, "a", addition) == DutchAddress(
        "1234ZX", 27, "a", addition
    )


@pytest.mark.parametrize(
    "addition", ["", "  ", "A1234", "GARAGE", "/1", "A-1", "é", "!", " B", 1]
)
def test_invalid_bag_additions(addition: object) -> None:
    with pytest.raises(InvalidAddress, match="home.address.house_number_addition"):
        DutchAddress.parse("1234ZX", 27, house_number_addition=addition)


@pytest.mark.parametrize("letter", ["", " ", " A ", "AB", "1", "é"])
def test_invalid_bag_house_letters(letter: str) -> None:
    with pytest.raises(InvalidAddress, match="home.address.house_letter"):
        DutchAddress.parse("1234ZX", 27, letter)


@pytest.mark.parametrize(
    ("letter", "addition"), [(None, None), ("a", None), (None, "bis"), ("a", "bis")]
)
def test_optional_bag_suffix_combinations(
    letter: str | None, addition: str | None
) -> None:
    assert DutchAddress.parse("1234ZX", 27, letter, addition) == DutchAddress(
        "1234ZX", 27, letter, addition
    )


def test_pdok_selects_exact_casing_among_case_variants(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lowercase = DOCUMENT | {
        "huisletter": "a",
        "huisnummertoevoeging": "bis",
        "nummeraanduiding_id": "0000200000000003",
    }
    mock_pdok(monkeypatch, [DOCUMENT, lowercase])
    resolved = pdok.resolve_address(DutchAddress("1234ZX", 27, "a", "bis"))
    assert resolved.bag_number_designation_id == lowercase["nummeraanduiding_id"]


@pytest.mark.parametrize("suffix", ["A", "BIS"])
def test_cached_address_identity_is_case_sensitive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, suffix: str
) -> None:
    path = config(tmp_path, HOME + ADDRESS + SUFFIXES)
    requests = mock_pdok(monkeypatch, [DOCUMENT])
    assert main([str(path)]) == 0
    profile = load_home_profile(path)
    assert profile is not None and profile.resolution is not None

    changed_suffixes = SUFFIXES.replace(f'"{suffix}"', f'"{suffix.lower()}"')
    config(tmp_path, HOME + ADDRESS + changed_suffixes)
    changed = load_home_profile(path)
    assert changed is not None
    assert changed.resolution is None and changed.coordinates is None
    assert len(requests) == 1


@pytest.mark.parametrize("has_suffixes", [True, False])
def test_legacy_cache_reuse_requires_case_safe_address(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, has_suffixes: bool
) -> None:
    path = config(tmp_path, HOME + ADDRESS + (SUFFIXES if has_suffixes else ""))
    document = DOCUMENT.copy()
    if not has_suffixes:
        del document["huisletter"]
        del document["huisnummertoevoeging"]
    mock_pdok(monkeypatch, [document])
    assert main([str(path)]) == 0

    sidecar = path.with_name(f"{path.name}.home.local.json")
    entry = json.loads(sidecar.read_text(encoding="utf-8"))
    entry.pop("matching_version", None)
    sidecar.write_text(json.dumps(entry), encoding="utf-8")
    profile = load_home_profile(path)
    assert profile is not None
    assert (profile.resolution is None) == has_suffixes
