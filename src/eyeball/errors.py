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
