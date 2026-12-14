from app.models.audit import AuditLog
from app.models.event import Attendance, Event, EventCategory, EventResponse
from app.models.job import Job
from app.models.notification import (
    Delivery,
    EngagementEvent,
    Notification,
    Preferences,
    PushSubscription,
)
from app.models.organization import Organization
from app.models.recommendation import TextVector
from app.models.sso import SsoConnection
from app.models.tag import Tag
from app.models.user import EmailToken, Session, User
from app.models.workday import SyncRun, WorkdayConnection

DOCUMENT_MODELS = [
    Organization,
    User,
    Session,
    EmailToken,
    EventCategory,
    Event,
    EventResponse,
    Attendance,
    Notification,
    Delivery,
    Preferences,
    PushSubscription,
    EngagementEvent,
    AuditLog,
    Job,
    Tag,
    WorkdayConnection,
    SyncRun,
    TextVector,
    SsoConnection,
]
