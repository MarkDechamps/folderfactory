"""Why a use case refused. The adapter (web server, CLI) decides how to present each kind; the message is for the person."""

from __future__ import annotations


class UseCaseError(Exception):
    """Base of every refusal; ``str(error)`` is the message shown to the person."""


class NotFound(UseCaseError):
    """The Run, inbox item or issue asked for does not exist."""


class Conflict(UseCaseError):
    """The request is fine but the current state forbids it (already answered, already picked, not stoppable)."""


class Invalid(UseCaseError):
    """The request itself is wrong (missing or malformed answer, number out of range)."""


class Malformed(UseCaseError):
    """An identifier is not safe to use as a path part."""


class NotConfigured(UseCaseError):
    """This server was started without a component the request needs (for example a GitHub project)."""


class Unavailable(UseCaseError):
    """A component that is configured cannot serve right now (for example no AI to answer questions)."""


class Upstream(UseCaseError):
    """A system outside the factory (GitHub, the AI) failed."""
