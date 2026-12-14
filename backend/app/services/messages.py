"""The wording of notifications, shared by the in-app list, email and push."""

from dataclasses import dataclass
from html import escape

from app.models.event import Event
from app.models.notification import MessageType, Topic

TITLES = {
    MessageType.ANNOUNCEMENT: "New event",
    MessageType.REMINDER: "Reminder",
    MessageType.STARTING: "Starting now",
    MessageType.CHANGED: "Changed",
    MessageType.CANCELLED: "Cancelled",
}
NOTES = {
    MessageType.CHANGED: "The time or place has changed.",
    MessageType.CANCELLED: "This event will not take place.",
}
TOPIC_NAMES = {
    Topic.ANNOUNCEMENTS: "new events",
    Topic.REMINDERS: "reminders",
    Topic.UPDATES: "changes and cancellations",
}


@dataclass(frozen=True)
class Message:
    title: str
    when: str
    where: str
    note: str | None
    reason: str

    @property
    def body(self) -> str:
        details = f"{self.when} · {self.where}"
        return f"{self.note} {details}" if self.note else details


def write_message(type: MessageType, event: Event, tags: list[str], organization: str) -> Message:
    start = event.starts_at_local
    title = " ".join(event.title.split())  # a line break would break the email subject
    if type is not MessageType.ANNOUNCEMENT:
        reason = "You responded to this event."
    elif tags:
        reason = f"Matches your profile: {', '.join(tags)}."
    else:
        reason = f"Sent to people at {organization}."
    return Message(
        title=f"{TITLES[type]}: {title}",
        when=f"{start:%a} {start.day} {start:%b %Y, %H:%M} ({event.timezone})",
        where=event.venue or "Online",
        note=NOTES.get(type),
        reason=reason,
    )


def email_text(message: Message, event_url: str, stop_url: str, topic: Topic) -> str:
    note = f"{message.note}\n\n" if message.note else ""
    return (
        f"{message.title}\n\n{note}When: {message.when}\nWhere: {message.where}\n\n"
        f"See the event and respond:\n{event_url}\n\n--\n{message.reason}\n"
        f"Stop emails about {TOPIC_NAMES[topic]}: {stop_url}\n"
    )


def email_html(message: Message, event_url: str, stop_url: str, topic: Topic) -> str:
    note = f"<p>{escape(message.note)}</p>" if message.note else ""
    button = (
        "display:inline-block;padding:10px 18px;border-radius:6px;background:#4f46e5;"
        "color:#ffffff;text-decoration:none"
    )
    return (
        '<!doctype html><html lang="en"><body style="font-family:sans-serif;color:#0f172a">'
        f'<h1 style="font-size:20px">{escape(message.title)}</h1>{note}'
        f"<p><strong>When:</strong> {escape(message.when)}<br>"
        f"<strong>Where:</strong> {escape(message.where)}</p>"
        f'<p><a href="{escape(event_url)}" style="{button}">See the event and respond</a></p>'
        f'<p style="font-size:13px;color:#475569">{escape(message.reason)}<br>'
        f'<a href="{escape(stop_url)}">Stop emails about {TOPIC_NAMES[topic]}</a></p>'
        "</body></html>"
    )
