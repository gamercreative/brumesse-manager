"""Runner auth: the HMAC signature a linked machine sends, checked by the real sign/verify."""
import unittest
from unittest import mock

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm import remote

KEY = "test-key-not-a-real-one"


class VerifyTest(unittest.TestCase):
    def setUp(self):
        remote._NONCE_SEEN.clear()

    def check(self, headers, method="GET", path="/api/status", body=b"", key=KEY):
        return remote.verify(key, method, path, body, headers)

    def test_signed_request_passes(self):
        self.assertEqual(self.check(remote.sign(KEY, "GET", "/api/status")), (True, ""))

    def test_post_body_is_signed(self):
        h = remote.sign(KEY, "POST", "/api/action", b'{"name": "start:llama"}')
        self.assertEqual(self.check(h, "POST", "/api/action", b'{"name": "start:llama"}'), (True, ""))

    def test_tampered_body_fails(self):
        h = remote.sign(KEY, "POST", "/api/action", b'{"name": "start:llama"}')
        self.assertEqual(self.check(h, "POST", "/api/action", b'{"name": "kill"}'), (False, "bad signature"))

    def test_other_path_or_method_fails(self):
        h = remote.sign(KEY, "GET", "/api/status")
        self.assertEqual(self.check(h, path="/api/logs?name=llama"), (False, "bad signature"))
        self.assertEqual(self.check(h, method="POST"), (False, "bad signature"))

    def test_query_string_is_part_of_the_signature(self):
        h = remote.sign(KEY, "GET", "/api/logs?name=llama")
        self.assertEqual(self.check(h, path="/api/logs?name=llama"), (True, ""))

    def test_wrong_key_fails(self):
        self.assertEqual(self.check(remote.sign("other", "GET", "/api/status")), (False, "bad signature"))

    def test_no_key_on_file_refuses_everything(self):
        for key in (None, ""):
            self.assertEqual(self.check(remote.sign("", "GET", "/api/status"), key=key), (False, "no pairing key"))

    def test_missing_headers(self):
        self.assertEqual(self.check({}), (False, "missing signature"))

    def test_replay_is_refused(self):
        h = remote.sign(KEY, "GET", "/api/status")
        self.assertEqual(self.check(h), (True, ""))
        self.assertEqual(self.check(h), (False, "replayed"))

    def test_bad_signature_does_not_burn_the_nonce(self):
        good = remote.sign(KEY, "GET", "/api/status")
        forged = dict(good, **{"X-HM-Signature": "0" * 64})
        self.assertEqual(self.check(forged), (False, "bad signature"))
        self.assertEqual(self.check(good), (True, ""))
        self.assertEqual(len(remote._NONCE_SEEN), 1)

    def test_old_timestamp_expires(self):
        with mock.patch.object(remote.time, "time", return_value=1_000_000):
            h = remote.sign(KEY, "GET", "/api/status")
        self.assertEqual(self.check(h), (False, "expired"))

    def test_old_nonces_are_pruned(self):
        remote._NONCE_SEEN["old"] = 0
        self.check(remote.sign(KEY, "GET", "/api/status"))
        self.assertNotIn("old", remote._NONCE_SEEN)


if __name__ == "__main__":
    unittest.main()
