"""Domain errors carry an HTTP-ish status so handlers can map them without knowing the rule that failed."""

from __future__ import annotations


class DomainError(Exception):
    status = 400


class Invalid(DomainError):
    status = 400


class Forbidden(DomainError):
    status = 403


class NotFound(DomainError):
    status = 404


class Busy(DomainError):
    """A concurrent first sign-in is still being set up — retry."""

    status = 503


class Conflict(DomainError):
    """Optimistic revision check lost — reload and retry."""

    status = 409
