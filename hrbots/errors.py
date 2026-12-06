"""The one exception type every layer uses for user-facing refusals."""


class GameError(Exception):
    """Raised when an action is not legal right now. The message is shown to the user."""
