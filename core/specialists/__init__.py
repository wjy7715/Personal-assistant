"""Specialist workers with narrow, testable responsibilities.

Each specialist receives user-provided content only.  External systems are
connected later through adapters and never from these modules directly.
"""

from .contracts import SpecialistRequest, SpecialistResult
from .document_summary import DocumentSummarySpecialist
from .document_intelligence import DocumentIntelligence, analyze_document_intelligence
from .group_summary import GroupSummarySpecialist
from .meeting_minutes import MeetingMinutesSpecialist
from .knowledge_capture import KnowledgeCaptureSpecialist
from .schedule_draft import ScheduleDraftSpecialist
from .task_planner import TaskPlannerSpecialist
from .decision_support import DecisionSupportSpecialist
from .file_organization import FileOrganizationSpecialist
from .learning_plan import LearningPlanSpecialist
from .wellness_habits import WellnessHabitsSpecialist

__all__ = [
    "DecisionSupportSpecialist",
    "DocumentSummarySpecialist",
    "DocumentIntelligence",
    "analyze_document_intelligence",
    "FileOrganizationSpecialist",
    "GroupSummarySpecialist",
    "KnowledgeCaptureSpecialist",
    "LearningPlanSpecialist",
    "MeetingMinutesSpecialist",
    "ScheduleDraftSpecialist",
    "SpecialistRequest",
    "SpecialistResult",
    "TaskPlannerSpecialist",
    "WellnessHabitsSpecialist",
]
