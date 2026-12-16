"""Custom exceptions for Dumbo Core."""


class DumboError(Exception):
    """Base exception for Dumbo."""


class ModelNotFoundError(DumboError):
    """Raised when a configured model file is missing."""


class ProviderError(DumboError):
    """Raised when an LLM provider fails."""


class MemoryError(DumboError):
    """Raised when memory operations fail."""
