"""Asynchronous client for TP-Link powerline / extender web API ("TDDP" over HTTP).

This package has no dependency on Home Assistant: it can be used and tested on
its own (``python -m tddp --help`` from the integration folder).
"""

from .client import TddpClient
from .errors import (
    CannotConnect,
    ForbiddenOperation,
    InvalidAuth,
    LoginBlocked,
    SessionInUse,
    TddpError,
    UnexpectedResponse,
)
from .protocol import Block, TddpResponse

__all__ = [
    "Block",
    "CannotConnect",
    "ForbiddenOperation",
    "InvalidAuth",
    "LoginBlocked",
    "SessionInUse",
    "TddpClient",
    "TddpError",
    "TddpResponse",
    "UnexpectedResponse",
]
