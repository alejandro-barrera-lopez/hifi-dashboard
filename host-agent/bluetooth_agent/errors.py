class AgentError(Exception):
    """A stable error code safe to return over the local protocol."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code
