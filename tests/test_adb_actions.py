import pytest

from battery_logger.adb import ADBClient, ADBError


def test_pair_and_connect_accept_valid_adb_output(monkeypatch):
    client = ADBClient("dummy-adb")
    commands = []

    def fake_run(args, timeout=20):
        commands.append(args)
        if args[0] == "pair":
            return "Successfully paired with 192.168.1.8:37001"
        return "connected to 192.168.1.8:5555"

    monkeypatch.setattr(client, "run", fake_run)
    assert "Successfully" in client.pair("192.168.1.8:37001", "123456")
    assert "connected" in client.connect("192.168.1.8:5555")
    assert commands[0] == ["pair", "192.168.1.8:37001", "123456"]
    assert commands[1] == ["connect", "192.168.1.8:5555"]


def test_pair_rejects_error_text_even_with_zero_exit(monkeypatch):
    client = ADBClient("dummy-adb")
    monkeypatch.setattr(client, "run", lambda args, timeout=20: "failed: Unable to connect")
    with pytest.raises(ADBError):
        client.pair("192.168.1.8:37001", "123456")


def test_connect_rejects_failure(monkeypatch):
    client = ADBClient("dummy-adb")
    monkeypatch.setattr(client, "run", lambda args, timeout=20: "failed to connect")
    with pytest.raises(ADBError):
        client.connect("192.168.1.8:5555")
