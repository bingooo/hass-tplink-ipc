"""Camera response handling at the HTTP boundary."""

import json
from unittest import TestCase
from unittest.mock import patch

import requests

from custom_components.tplink_ipc.api import TPIPCApiError, TPLinkIPCApiClient


def response(body, status=200):
    result = requests.Response()
    result.status_code = status
    result._content = body if isinstance(body, bytes) else json.dumps(body).encode()
    return result


def challenge(**fields):
    return response(
        {"data": {"nonce": "n", "key": "test", "encrypt_type": "3", **fields}}, 401
    )


def lens(enabled, **fields):
    return response({"lens_mask": {"lens_mask_info": {"enabled": enabled}}, **fields})


class TestCameraAPI(TestCase):
    def setUp(self):
        # Cover both the unauthenticated challenge and replacement sessions.
        self.send = self.enterContext(patch.object(requests.Session, "send"))
        self.client = TPLinkIPCApiClient("camera.invalid", "test", "dummy")
        self.addCleanup(lambda: self.client.session.close())
        self.read = self.client.get_lens_mask_status

    def test_invalid_challenge_stops_before_login(self):
        for reply in (
            response([]),
            response({"data": None}),
            challenge(key=1),
            challenge(encrypt_type=[]),
        ):
            with self.subTest(reply=reply.content):
                self.send.side_effect = [reply]
                with self.assertRaises(TPIPCApiError):
                    self.read()

    def test_invalid_public_key_preserves_encryption_error(self):
        self.send.side_effect = [challenge(encrypt_type=["3", "2"], key="invalid")]
        with self.assertRaises(TPIPCApiError) as caught:
            self.read()
        self.assertIsInstance(caught.exception.__cause__, ValueError)
        self.assertIsNone(self.client.stok)

    def test_invalid_login_does_not_cache_a_token(self):
        for body in (None, [], {}, {"stok": 0}):
            with self.subTest(body=body):
                self.send.side_effect = [challenge(), response(body)]
                with self.assertRaises(TPIPCApiError):
                    self.read()
                self.assertIsNone(self.client.stok)

    def test_invalid_lens_mask_response(self):
        self.client.stok = "cached"
        for body in (
            b"not JSON",
            [],
            {"lens_mask": None},
            {"lens_mask": {"lens_mask_info": []}},
        ):
            with self.subTest(body=body):
                self.send.side_effect = [response(body)]
                with self.assertRaises(TPIPCApiError):
                    self.read()

    def test_only_explicit_on_and_off_are_valid(self):
        self.client.stok = "cached"
        for value in (None, "", "unknown", "ON", 0, 1, True, False, [], {}):
            with self.subTest(enabled=value):
                self.send.side_effect = [lens(value)]
                with self.assertRaises(TPIPCApiError):
                    self.read()

    def test_compatible_success_codes_and_numeric_token_reuse(self):
        self.send.side_effect = [
            challenge(),
            response({"stok": 123}),
            lens("on"),
            lens("off", error_code=0),
            lens("on", error_code="0"),
            lens("off", error_code=0.0),
        ]
        with self.assertNoLogs("custom_components.tplink_ipc.api", level="WARNING"):
            for expected in (True, False, True, False):
                self.assertIs(self.read(), expected)
        for call in self.send.call_args_list[2:]:
            self.assertEqual(call.args[0].url, "http://camera.invalid/stok=123/ds")
            self.assertEqual(json.loads(call.args[0].body)["method"], "get")

    def test_error_takes_precedence_over_stale_state(self):
        self.client.stok = "cached"
        for code in (-1, "-1", None, False, True, "00", [], {}):
            with self.subTest(code=code):
                self.send.side_effect = [lens("off", error_code=code)]
                with self.assertRaises(TPIPCApiError) as caught:
                    self.read()
                self.assertEqual(caught.exception.error_code, code)

    def test_stale_state_after_one_retry_is_rejected(self):
        self.client.stok = "old"
        expired = lens("on", error_code=-40401)
        self.send.side_effect = [
            expired,
            challenge(),
            response({"stok": "00123"}),
            expired,
        ]
        with self.assertRaises(TPIPCApiError) as caught:
            self.read()
        self.assertEqual(caught.exception.error_code, -40401)
        self.assertEqual(
            self.send.call_args.args[0].url, "http://camera.invalid/stok=00123/ds"
        )
