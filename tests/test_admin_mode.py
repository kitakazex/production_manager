import unittest
from admin_mode import AdminMode


class AdminModeTests(unittest.TestCase):
    def test_initial_mode_is_normal(self):
        self.assertFalse(AdminMode().enabled)

    def test_unconfirmed_entry_is_rejected(self):
        mode = AdminMode()
        self.assertFalse(mode.set_enabled(True))
        self.assertFalse(mode.enabled)

    def test_confirmed_entry(self):
        mode = AdminMode()
        self.assertTrue(mode.set_enabled(True, confirmed=True))
        self.assertTrue(mode.enabled)

    def test_exit_without_confirmation(self):
        mode = AdminMode()
        mode.set_enabled(True, confirmed=True)
        self.assertFalse(mode.set_enabled(False))
        self.assertFalse(mode.enabled)

    def test_new_session_does_not_inherit_mode(self):
        mode = AdminMode()
        mode.set_enabled(True, confirmed=True)
        self.assertFalse(AdminMode().enabled)

    def test_reentry_requires_confirmation(self):
        mode = AdminMode()
        mode.set_enabled(True, confirmed=True)
        mode.set_enabled(False)
        self.assertFalse(mode.set_enabled(True))
