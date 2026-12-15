"""Exceptions raised by the TDDP client."""


class TddpError(Exception):
    """Base class for all TDDP client errors."""


class CannotConnect(TddpError):
    """The device cannot be reached, or the connection dropped twice in a row."""


class InvalidAuth(TddpError):
    """The device rejected the password."""


class LoginBlocked(TddpError):
    """The device refuses logins for now (locked after failed attempts, sessions full...).

    Raised before sending the password when only one attempt is left, so the
    client never triggers the device's 2-hour lock itself.
    """


class SessionInUse(TddpError):
    """Someone else (usually the web interface) has the device's only session.

    The client steps aside for a while instead of logging in again, which would
    log the other user out. Writes asked by the user still take the session.
    """

    def __init__(self, message: str, retry_after: float) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class UnexpectedResponse(TddpError):
    """The device answered something the client does not understand."""


class ForbiddenOperation(TddpError):
    """The caller asked for an operation the client refuses to perform."""
