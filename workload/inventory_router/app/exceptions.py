

class RouterError(Exception):
    """Base exception for inventory router errors."""
    pass


class RoutingConfigNotFoundError(RouterError):
    """Raised when routing configuration is missing."""
    pass


class InvalidInventoryTargetError(RouterError):
    """Raised when the active inventory target is invalid."""
    pass


class CircuitBreakerOpenError(RouterError):
    """Raised when the active inventory circuit breaker is open."""
    pass


class RoutingConfigReadError(RouterError):
    """Raised when DynamoDB routing configuration cannot be read."""
    pass


class InventoryInvocationError(RouterError):
    """Raised when invoking the inventory Lambda fails."""
    pass
