"""Exceptions shared by the application, execution and API layers."""


class LabFlowError(Exception):
    """Base for application-defined errors."""


class ResourceNotFoundError(ValueError, LabFlowError):
    """The requested station resource does not exist."""


class ConflictError(ValueError, LabFlowError):
    """The submitted state version or transition is no longer applicable."""
