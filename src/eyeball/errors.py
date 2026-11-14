class EyeballError(Exception):
    """Base for all eyeball errors."""


class NotFound(EyeballError):
    """No task with that id."""


class ValidationError(EyeballError):
    """Caller supplied a bad field value."""


class TransitionError(EyeballError):
    """Illegal status transition."""


class PermissionDenied(EyeballError):
    """The actor is not allowed to perform this transition."""


class Conflict(EyeballError):
    """Well-formed request, wrong state of the world.

    Distinct from ValidationError because the caller did nothing wrong:
    asking eyeball to stop a service it never started is a reasonable
    request with an answer of "not mine to stop".
    """


class TerminalLocked(PermissionDenied):
    """A remote caller may not use the terminal without a current unlock.

    `reason` is "locked" (no valid unlock token), "no_password" (the host
    has no terminal password, so nothing can unlock it remotely) or
    "locked_out" (too many wrong passwords from this device).
    """

    REASONS = ("locked", "no_password", "locked_out")

    def __init__(self, reason: str = "locked"):
        if reason not in self.REASONS:
            raise ValueError(f"unknown terminal lock reason {reason!r}")
        super().__init__(reason)
        self.reason = reason
