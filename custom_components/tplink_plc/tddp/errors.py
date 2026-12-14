"""Exceptions raised by the TDDP client."""


class TddpError(Exception):
    """Base class for all TDDP client errors."""


class CannotConnect(TddpError):
    """The device cannot be reached, or the connection dropped twice in a row."""


class InvalidAuth(TddpError):
    """The device rejected the password."""


class UnexpectedResponse(TddpError):
    """The device answered something the client does not understand."""


class ForbiddenOperation(TddpError):
    """The caller asked for an operation the client refuses to perform."""
