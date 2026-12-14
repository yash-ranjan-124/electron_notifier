from app.models.audit import AuditLog
from app.models.event import Event, EventCategory
from app.models.organization import Organization
from app.models.user import EmailToken, Session, User

DOCUMENT_MODELS = [Organization, User, Session, EmailToken, EventCategory, Event, AuditLog]
