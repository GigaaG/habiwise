import json
from datetime import date
from http.client import HTTPMessage
from io import BytesIO
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPSHandler, ProxyHandler, Request

import pytest

from habiwise import hvc, knmi_edr, open_meteo, pdok, wow
from habiwise.home import Coordinates, DutchAddress

ADDRESS = DutchAddress("1234ZX", 27)


@pytest.fixture
def redirect(monkeypatch: pytest.MonkeyPatch) -> list[Request]:
    requests: list[Request] = []

    class RedirectResponse(BytesIO):
        code = 302
        msg = "Found"

        def info(self) -> HTTPMessage:
            headers = HTTPMessage()
            headers["Location"] = "https://redirect.invalid/"
            return headers

    def https_open(handler: HTTPSHandler, request: Request) -> RedirectResponse:
        requests.append(request)
        if len(requests) > 1:
            pytest.fail("The provider redirect must not be followed")
        return RedirectResponse()

    def no_proxy(
        handler: ProxyHandler, request: Request, proxy: str, kind: str
    ) -> None:
        # Preserve the real opener and response handlers with a direct test transport.
        return None

    monkeypatch.setattr(ProxyHandler, "proxy_open", no_proxy)
    monkeypatch.setattr(HTTPSHandler, "https_open", https_open)
    return requests


def test_knmi_refuses_redirect_with_authorization(
    redirect: list[Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    key = "fictional-redirect-test-key"
    monkeypatch.setenv(knmi_edr.API_KEY_ENV, key)

    with pytest.raises(
        knmi_edr.KnmiProviderError, match="unexpected redirect"
    ) as error:
        knmi_edr.list_stations()

    (request,) = redirect
    assert urlsplit(request.full_url).hostname == "api.dataplatform.knmi.nl"
    assert request.get_header("Authorization") == key
    assert key not in str(error.value)


def test_hvc_refuses_redirect_on_household_request(redirect: list[Request]) -> None:
    with pytest.raises(
        hvc.ServiceUnavailable, match="address lookup is unavailable"
    ) as error:
        hvc.fetch_collections(ADDRESS, date(2026, 12, 14))

    (request,) = redirect
    assert urlsplit(request.full_url).hostname == "www.hvcgroep.nl"
    assert request.get_method() == "POST"
    assert isinstance(request.data, bytes)
    assert json.loads(request.data) == {"postal_code": "1234ZX", "house_number": "27"}
    assert "1234ZX" not in str(error.value)


def test_hvc_refuses_redirect_on_calendar_request(
    redirect: list[Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    bag_id = "0000000000000001"
    monkeypatch.setattr(hvc, "_lookup_address", lambda address: bag_id)

    with pytest.raises(
        hvc.ServiceUnavailable, match="calendar for 2026 is unavailable"
    ) as error:
        hvc.fetch_collections(ADDRESS, date(2026, 12, 14))

    (request,) = redirect
    url = urlsplit(request.full_url)
    assert url.hostname == "www.hvcgroep.nl"
    assert url.path == "/proxy/api/app/v2/waste/pickup/calendar"
    assert parse_qs(url.query) == {"bagid": [bag_id], "year": ["2026"]}
    assert bag_id not in str(error.value)


def test_open_meteo_refuses_redirect_on_coordinate_request(
    redirect: list[Request],
) -> None:
    with pytest.raises(open_meteo.WeatherProviderError, match="unavailable") as error:
        open_meteo.fetch_forecast(Coordinates(52.3, 5.1))

    (request,) = redirect
    url = urlsplit(request.full_url)
    assert url.hostname == "api.open-meteo.com"
    query = parse_qs(url.query)
    assert (query["latitude"], query["longitude"]) == (["52.3"], ["5.1"])
    assert "52.3" not in str(error.value) and "5.1" not in str(error.value)


def test_pdok_refuses_redirect_on_address_request(redirect: list[Request]) -> None:
    with pytest.raises(
        pdok.ServiceUnavailable, match="PDOK Locatieserver is unavailable"
    ) as error:
        pdok.resolve_address(ADDRESS)

    (request,) = redirect
    url = urlsplit(request.full_url)
    assert url.hostname == "api.pdok.nl"
    assert parse_qs(url.query)["q"] == ["postcode:1234ZX AND huisnummer:27"]
    assert "1234ZX" not in str(error.value)


def test_wow_refuses_redirect_on_snapshot_request(redirect: list[Request]) -> None:
    with pytest.raises(wow.WowProviderError, match="unexpected redirect"):
        wow.fetch_snapshot()

    (request,) = redirect
    assert request.full_url == wow.ENDPOINT
