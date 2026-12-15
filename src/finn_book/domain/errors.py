"""Errors whose message is meant to be shown to the user."""


class DomainError(Exception):
    """Base class. `str(error)` is safe, user-facing pt-BR text."""


class ValidationError(DomainError):
    pass


class ConflictError(DomainError):
    pass


class NotFoundError(DomainError):
    pass
