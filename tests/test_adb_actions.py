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


def test_connect_rejects_refused_even_when_output_mentions_connected_to(monkeypatch):
    client = ADBClient("dummy-adb")
    output = (
        "cannot connect to 192.168.1.24:41429: 由于目标计算机积极拒绝，无法连接。 (10061)\n"
        "connected to 192.168.1.24:41429"
    )
    monkeypatch.setattr(client, "run", lambda args, timeout=20: output)
    with pytest.raises(ADBError) as excinfo:
        client.connect("192.168.1.24:41429")
    message = str(excinfo.value)
    assert "拒绝" in message
    assert "10061" in message
    assert "无线调试" in message
    assert "刷新端口" in message
    assert getattr(excinfo.value, "raw_output", "") == output


def test_connect_accepts_restart_notice_and_already_connected(monkeypatch):
    client = ADBClient("dummy-adb")
    monkeypatch.setattr(
        client,
        "run",
        lambda args, timeout=20: "restarting in TCP mode port: 41429\nconnected to 192.168.1.24:41429",
    )
    assert "connected to" in client.connect("192.168.1.24:41429")

    monkeypatch.setattr(client, "run", lambda args, timeout=20: "already connected to 192.168.1.24:41429")
    assert "already connected" in client.connect("192.168.1.24:41429")


def test_pair_failure_hints_are_actionable(monkeypatch):
    client = ADBClient("dummy-adb")
    monkeypatch.setattr(
        client,
        "run",
        lambda args, timeout=20: "Failed: Wrong password or connection was dropped.",
    )
    with pytest.raises(ADBError) as excinfo:
        client.pair("192.168.1.8:37001", "123456")
    assert "配对码" in str(excinfo.value)


def test_refresh_wireless_address_reads_port_from_online_device(monkeypatch):
    client = ADBClient("dummy-adb")
    calls = []
    state = {"old_property": True}

    def fake_run(args, timeout=20):
        calls.append(args)
        if args[0] == "devices":
            if ["-s", "192.168.1.24:41429", "shell", "getprop", "service.adb.tls.port"] in calls:
                return "List of devices attached\n"
            return "List of devices attached\nR58M123ABC\tdevice"
        if args[:2] == ["-s", "R58M123ABC"] and args[-1] == "service.adb.tls.port":
            return "43567"
        if args[:2] == ["-s", "192.168.1.24:41429"] and args[-1] == "service.adb.tls.port":
            raise ADBError("offline")
        if args[0] == "connect":
            return f"connected to {args[1]}"
        return ""

    monkeypatch.setattr(client, "run", fake_run)
    new_address, output = client.refresh_wireless_address("192.168.1.24:41429")
    assert new_address == "192.168.1.24:43567"
    assert "connected to" in output
    assert ["connect", "192.168.1.24:43567"] in calls


def test_refresh_wireless_address_raises_when_phone_not_reachable(monkeypatch):
    client = ADBClient("dummy-adb")

    def fake_run(args, timeout=20):
        if args[0] == "devices":
            return "List of devices attached\n"
        raise ADBError("device offline")

    monkeypatch.setattr(client, "run", fake_run)
    with pytest.raises(ADBError) as excinfo:
        client.refresh_wireless_address("192.168.1.24:41429")
    assert "USB" in str(excinfo.value)


def test_refresh_wireless_address_reports_disabled_wireless_debugging(monkeypatch):
    client = ADBClient("dummy-adb")

    def fake_run(args, timeout=20):
        if args[0] == "devices":
            return "List of devices attached\nR58M123ABC\tdevice"
        if args[-1] == "service.adb.tls.port":
            return ""
        return ""

    monkeypatch.setattr(client, "run", fake_run)
    with pytest.raises(ADBError) as excinfo:
        client.refresh_wireless_address("192.168.1.24:41429")
    assert "无线调试" in str(excinfo.value)
    assert "未开启" in str(excinfo.value)


def test_refresh_wireless_address_rejects_already_online_address(monkeypatch):
    client = ADBClient("dummy-adb")
    monkeypatch.setattr(client, "run", lambda args, timeout=20: "List of devices attached\n192.168.1.24:41429\tdevice")
    with pytest.raises(ADBError) as excinfo:
        client.refresh_wireless_address("192.168.1.24:41429")
    assert "当前在线" in str(excinfo.value)
