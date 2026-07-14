from __future__ import annotations


class DomainError(Exception):
    """Expected user-facing game error."""


class PermissionDenied(DomainError):
    """The actor is not allowed to perform this action."""


class NotFound(DomainError):
    """The requested room, game, round, or guess is not available."""


class InvalidState(DomainError):
    """The operation does not apply to the current state."""


class ValidationError(DomainError):
    """User input failed a domain rule."""
