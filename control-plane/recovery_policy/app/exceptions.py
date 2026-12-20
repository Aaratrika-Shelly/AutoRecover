"""Domain exceptions for Recovery Policy Engine."""


class PolicyEngineError(Exception):
    """Base exception for all Recovery Policy Engine errors."""


class PolicyConfigurationError(PolicyEngineError):
    """Raised when recovery policy definitions are invalid."""


class PolicyPersistenceError(PolicyEngineError):
    """Raised when reading or reserving policy guardrail state in DynamoDB fails."""


class GuardrailReservationConflictError(PolicyEngineError):
    """Raised internally when a concurrent worker wins an atomic guardrail reservation."""
