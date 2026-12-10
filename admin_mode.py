"""Session-local correction mode; not authentication or a DB constraint bypass."""


class AdminMode:
    def __init__(self):
        self._enabled = False

    @property
    def enabled(self):
        return self._enabled

    def set_enabled(self, requested: bool, *, confirmed: bool = False):
        """Entering requires explicit confirmation; leaving never does."""
        if not requested:
            self._enabled = False
        elif confirmed:
            self._enabled = True
        return self._enabled
