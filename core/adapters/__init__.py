"""External capability adapters with explicit authorization and audit boundaries."""

from .contracts import AdapterExecutionRequest, AdapterExecutionResult
from .registry import DEFAULT_ADAPTER_REGISTRY, AdapterRegistry, LocalDryRunAdapter
from .local_text_import import ImportedDocument, ImportedTextDocument, read_uploaded_document, read_uploaded_text
from .calendar_ics import CalendarIcsDraft, create_calendar_ics_draft

__all__ = [
    "AdapterExecutionRequest",
    "AdapterExecutionResult",
    "AdapterRegistry",
    "DEFAULT_ADAPTER_REGISTRY",
    "LocalDryRunAdapter",
    "ImportedTextDocument",
    "ImportedDocument",
    "read_uploaded_document",
    "read_uploaded_text",
    "CalendarIcsDraft",
    "create_calendar_ics_draft",
]
