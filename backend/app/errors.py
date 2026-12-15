class ActionError(Exception):
    """A validated request conflicts with current state."""

    def __init__(self, code: str, status: int = 409):
        super().__init__(code)
        self.status = status
