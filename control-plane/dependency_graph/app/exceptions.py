"""Domain exceptions for dependency graph initialization and routing reads."""


class DependencyGraphError(Exception):
    """Base exception for all dependency graph and blast-radius errors."""


class GraphValidationError(DependencyGraphError):
    """Raised when the static dependency graph specification fails validation."""


class RoutingConfigNotFoundError(DependencyGraphError):
    """Raised when the routing configuration record does not exist in DynamoDB."""


class RoutingConfigReadError(DependencyGraphError):
    """Raised when DynamoDB cannot be read or returns an invalid routing payload."""
