from __future__ import annotations

import base64
import importlib.util
import sys
import unittest
from pathlib import Path


def _load_module():
    path = Path(__file__).with_name("xiaomi_health_cloud.py")
    spec = importlib.util.spec_from_file_location(
        "xiaomi_health_cloud_under_test",
        path,
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


cloud = _load_module()


class _NoNetwork:
    def get(self, *_args: object, **_kwargs: object) -> object:
        raise AssertionError("cached session must not call the login endpoint")

    def close(self) -> None:
        pass


class MiHealthCloudClientCacheTest(unittest.TestCase):
    def _cached_client(self) -> cloud.MiHealthCloudClient:
        client = cloud.MiHealthCloudClient(
            xiaomi_user_id="9164228",
            pass_token="pass-token",
            c_user_id="c-user",
            service_token="service-token",
            ssecurity=base64.b64encode(b"secret").decode(),
        )
        client._http.close()
        client._http = _NoNetwork()
        return client

    def test_cached_session_skips_login_request(self) -> None:
        client = self._cached_client()

        client.connect()

        self.assertTrue(client.used_cached_session)
        self.assertEqual(
            {
                "c_user_id": "c-user",
                "service_token": "service-token",
                "ssecurity": base64.b64encode(b"secret").decode(),
            },
            client.session(),
        )

    def test_request_refreshes_once_when_cached_session_expires(self) -> None:
        client = self._cached_client()
        client.connect()
        calls: list[object] = []

        def fake_post(path: str, _payload: dict) -> dict:
            calls.append(path)
            if len(calls) == 1:
                raise cloud.MiHealthAuthError("expired")
            return {"ok": True}

        def fake_connect(*, force: bool = False) -> None:
            calls.append(("connect", force))

        client._post = fake_post
        client.connect = fake_connect

        self.assertEqual({"ok": True}, client._request("/api", {}))
        self.assertEqual(["/api", ("connect", True), "/api"], calls)


if __name__ == "__main__":
    unittest.main()
