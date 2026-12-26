"""Keep tests local even on developer machines with cloud credentials configured."""
import ipaddress
import socket

import pytest


@pytest.fixture(autouse=True)
def local_only(monkeypatch):
    for key in ("GEMINI_API_KEY", "ADAPTION_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.setenv(key, "")
    original = socket.socket.connect

    def connect(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            host = address[0]
            if host != "localhost" and not ipaddress.ip_address(host).is_loopback:
                pytest.fail("Test attempted a non-loopback connection. Mock the provider.")
        return original(sock, address)

    monkeypatch.setattr(socket.socket, "connect", connect)
