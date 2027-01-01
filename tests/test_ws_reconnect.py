from unittest.mock import Mock

import jellyfin_kodi.entrypoint.service as service_module
import jellyfin_kodi.jellyfin.ws_client as ws_client_module


def _ws_client(monkeypatch, default=True):
    monkeypatch.setattr(ws_client_module.time, "sleep", lambda _: None)
    monkeypatch.setattr(ws_client_module, "settings", lambda *args, **kwargs: False)
    monkeypatch.setattr(ws_client_module, "KeepAlive", Mock())

    client = Mock()
    client.config.data = {"app.default": default}
    client.auth.server_id = "server"
    return ws_client_module.WSClient(client), client


def _reconnect_calls(client):
    return [
        c for c in client.callback.call_args_list if c.args[0] == "WebSocketReconnected"
    ]


def test_first_websocket_open_does_not_request_sync(monkeypatch):
    wsc, client = _ws_client(monkeypatch)

    wsc.on_open(Mock())

    assert _reconnect_calls(client) == []


def test_websocket_reconnect_requests_sync(monkeypatch):
    wsc, client = _ws_client(monkeypatch)

    wsc.on_open(Mock())
    wsc.on_open(Mock())

    assert len(_reconnect_calls(client)) == 1
    assert _reconnect_calls(client)[0].args[1] == {}


def test_websocket_reconnect_of_additional_server_carries_server_id(monkeypatch):
    wsc, client = _ws_client(monkeypatch, default=False)

    wsc.on_open(Mock())
    wsc.on_open(Mock())

    assert _reconnect_calls(client)[0].args[1] == {"ServerId": "server"}


def _service(monkeypatch, enabled_settings):
    monkeypatch.setattr(
        service_module,
        "settings",
        lambda name, *args, **kwargs: name in enabled_settings,
    )
    service = service_module.Service.__new__(service_module.Service)
    service.library_thread = Mock()
    return service


def _notify(service, data):
    service.onNotification(
        "plugin.video.jellyfin",
        "Other.WebSocketReconnected",
        "[%s]" % service_module.json.dumps(data),
    )


def test_service_fast_syncs_after_reconnect(monkeypatch):
    service = _service(monkeypatch, {"SyncInstallRunDone.bool", "kodiCompanion.bool"})

    _notify(service, {})

    service.library_thread.fast_sync.assert_called_once_with()


def test_service_ignores_reconnect_without_companion(monkeypatch):
    service = _service(monkeypatch, {"SyncInstallRunDone.bool"})

    _notify(service, {})

    service.library_thread.fast_sync.assert_not_called()


def test_service_ignores_reconnect_of_additional_server(monkeypatch):
    service = _service(monkeypatch, {"SyncInstallRunDone.bool", "kodiCompanion.bool"})

    _notify(service, {"ServerId": "server"})

    service.library_thread.fast_sync.assert_not_called()
