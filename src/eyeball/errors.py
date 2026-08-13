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
