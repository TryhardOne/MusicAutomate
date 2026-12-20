"""utils.is_gone: nur HTTP 404/410 gelten als "Seite endgueltig weg"."""

import unittest
from unittest import mock

import requests

from musicautomate.shops import hypeddit, utils


def _http_error(status):
    resp = requests.Response()
    resp.status_code = status
    return requests.HTTPError(f"{status}", response=resp)


class TestIsGone(unittest.TestCase):
    def test_404_und_410(self):
        self.assertTrue(utils.is_gone(_http_error(404)))
        self.assertTrue(utils.is_gone(_http_error(410)))

    def test_falsy_response_zaehlt(self):
        # requests.Response ist bei 4xx falsy — darf nicht per Truthiness
        # geprueft werden.
        err = _http_error(404)
        self.assertFalse(bool(err.response))
        self.assertTrue(utils.is_gone(err))

    def test_transiente_status(self):
        for status in (401, 403, 429, 500, 502, 503):
            self.assertFalse(utils.is_gone(_http_error(status)), status)

    def test_ohne_response_oder_kein_httperror(self):
        self.assertFalse(utils.is_gone(requests.HTTPError("404")))
        self.assertFalse(utils.is_gone(requests.ConnectionError("weg")))
        self.assertFalse(utils.is_gone(requests.Timeout("lahm")))
        self.assertFalse(utils.is_gone(RuntimeError("404")))

    def test_hypeddit_nutzt_gemeinsamen_helper(self):
        self.assertIs(hypeddit._is_gone, utils.is_gone)


if __name__ == "__main__":
    unittest.main()
