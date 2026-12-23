"""User-facing errors. Every one carries an optional suggested fix."""

from __future__ import annotations


class SchemaVizError(Exception):
    """Base class for errors that SchemaViz expects and explains."""

    def __init__(self, message: str, *, suggestion: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.suggestion = suggestion


class ConfigError(SchemaVizError):
    """The configuration file or an option is invalid."""


class ConnectionFailedError(SchemaVizError):
    """The database could not be reached or opened."""


class PlanError(SchemaVizError):
    """The requested dataset cannot be generated safely."""


class GenerationError(SchemaVizError):
    """A row satisfying every constraint could not be produced."""


class SafetyError(SchemaVizError):
    """A write was refused by the safety model."""


class CancelledError(SchemaVizError):
    """The user stopped a run. Nothing was kept."""


class ApplyError(SchemaVizError):
    """Inserting into the database failed; the transaction was rolled back."""
