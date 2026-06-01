import os
import unittest
from pathlib import Path

import app


class AppTests(unittest.TestCase):
    def test_safe_path_uses_fallback(self):
        fallback = Path("downloads").resolve()
        self.assertEqual(app.safe_path("", fallback), fallback)

    def test_safe_path_resolves_user_input(self):
        resolved = app.safe_path(".")
        self.assertEqual(resolved, Path(".").resolve())

    def test_authorization_is_open_without_token(self):
        old_token = app.APP_TOKEN
        try:
            app.APP_TOKEN = ""
            self.assertTrue(app.is_authorized({}))
        finally:
            app.APP_TOKEN = old_token


if __name__ == "__main__":
    unittest.main()
