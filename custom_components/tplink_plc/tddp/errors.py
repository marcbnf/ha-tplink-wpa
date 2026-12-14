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


class UnexpectedResponse(TddpError):
    """The device answered something the client does not understand."""


class ForbiddenOperation(TddpError):
    """The caller asked for an operation the client refuses to perform."""
