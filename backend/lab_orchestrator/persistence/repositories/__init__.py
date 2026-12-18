"""Panel repositories share one Store, controller lock and transaction boundary."""

from ._common import utc
from .audit_repository import AuditRepository
from .batch_repository import BatchRepository
from .configuration_repository import ConfigurationRepository
from .history_repository import HistoryRepository
from .recipe_repository import RecipeRepository


class Repository(
    ConfigurationRepository,
    RecipeRepository,
    AuditRepository,
    BatchRepository,
    HistoryRepository,
):
    """All operations use the single Store initialized for this panel."""


__all__ = [
    "Repository",
    "ConfigurationRepository",
    "RecipeRepository",
    "AuditRepository",
    "BatchRepository",
    "HistoryRepository",
    "utc",
]
