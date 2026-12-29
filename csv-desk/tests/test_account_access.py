"""Local operator lifecycle using an isolated identity database."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from preview import security


class AccessTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = security.Security(tmp.name)
        self.old = "first-synthetic-password"
        self.new = "next-synthetic-password"
        self.store.provision("A", "worker", "staff", self.old)
        self.store.provision("B", "other", "admin", self.old)

    def test_disable_and_return(self):
        s = self.store
        tokens = [s.login("worker", self.old) for _ in range(2)]
        other = s.login("other", self.old)
        with self.assertRaises(ValueError):
            s.manage_account("B", "worker", "disable")
        s.session(tokens[0])
        s.manage_account("A", "worker", "disable")
        for token in tokens:
            with self.assertRaises(security.Denied):
                s.session(token)
        with self.assertRaises(security.Denied):
            s.login("worker", self.old)
        with self.assertRaises(ValueError):
            s.manage_account("A", "worker", "reset-password", self.new)
        s.manage_account("A", "worker", "reactivate", self.new)
        with self.assertRaises(security.Denied):
            s.login("worker", self.old)
        self.assertEqual(s.session(s.login("worker", self.new))["role"], "staff")
        self.assertNotIn("worker", str(s.history(s.session(other))))

    def test_reset_during_sign_in(self):
        s = self.store
        prior = s.login("worker", self.old)
        digest = security.password_digest

        def change_during_hash(password, salt):
            with patch.object(security, "password_digest", digest):
                s.manage_account("A", "worker", "reset-password", self.new)
            return digest(password, salt)

        with (
            patch.object(security, "password_digest", change_during_hash),
            self.assertRaises(security.Denied),
        ):
            s.login("worker", self.old)
        with self.assertRaises(security.Denied):
            s.session(prior)
        s.session(s.login("worker", self.new))
