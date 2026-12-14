import _socket
import socket
from urllib.request import ProxyHandler, build_opener

import pytest


@pytest.mark.parametrize(
    ("operation", "host"),
    [
        ("connect", "192.0.2.1"),
        ("connect_ex", "192.0.2.1"),
        ("sendto", "192.0.2.1"),
        ("connect", "127.0.0.1"),
    ],
)
def test_blocks_ip_socket_operations(operation: str, host: str) -> None:
    address = (host, 443)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
        # A closed socket keeps this test offline even if the guard is absent.
        client.close()
        with pytest.raises(pytest.fail.Exception, match="Network access is disabled"):
            if operation == "sendto":
                client.sendto(b"offline test", address)
            else:
                getattr(client, operation)(address)


@pytest.mark.parametrize("use_http", [False, True])
def test_blocks_dns_and_real_http_transport(
    monkeypatch: pytest.MonkeyPatch, use_http: bool
) -> None:
    def unexpected_resolver(*args: object, **kwargs: object) -> None:
        pytest.fail("The guard must stop the request before the system resolver")

    monkeypatch.setattr(_socket, "getaddrinfo", unexpected_resolver)
    with pytest.raises(pytest.fail.Exception, match="Network access is disabled"):
        if use_http:
            build_opener(ProxyHandler({})).open("https://provider.invalid/")
        else:
            socket.getaddrinfo("provider.invalid", 443)


def test_preserves_local_socket_pairs() -> None:
    left, right = socket.socketpair()
    with left, right:
        right.settimeout(1)
        left.sendall(b"offline")
        assert right.recv(7) == b"offline"
