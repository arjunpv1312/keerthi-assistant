from email.message import EmailMessage
import hashlib
import os
import re
import secrets
import smtplib
import ssl

EMAIL_RE = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$"
)
MAX_RECIPIENT_CHARS = 254
MAX_SUBJECT_CHARS = 200
MAX_BODY_CHARS = 4000

EMAIL_TOOL_SCHEMA = {
    "name": "prepare_email_draft",
    "description": (
        "Prepare an email draft for the user to review and explicitly confirm "
        "before sending. This tool never sends an email directly."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "to": {"type": "string", "description": "Recipient email address."},
            "subject": {"type": "string", "description": "Email subject line."},
            "body": {"type": "string", "description": "Plain-text email body."},
        },
        "required": ["to", "subject", "body"],
        "additionalProperties": False,
    },
}


class EmailNotConfiguredError(RuntimeError):
    """Raised when SMTP settings are missing."""


def _has_header_injection(value: str) -> bool:
    return "\r" in value or "\n" in value or "\x00" in value


def validate_email_fields(
    recipient, subject, body
) -> tuple[tuple[str, str, str] | None, str | None]:
    """Validate recipient, subject, and body, rejecting header injection and oversizes."""
    if not isinstance(recipient, str) or not isinstance(subject, str) or not isinstance(body, str):
        return None, "recipient, subject, and body must be strings"

    if _has_header_injection(recipient) or _has_header_injection(subject):
        return None, "recipient and subject must not contain newlines"
    if "\x00" in body:
        return None, "body contains invalid null byte"

    clean_to = recipient.strip()
    clean_subject = subject.strip()
    clean_body = body.strip()

    if not clean_to or len(clean_to) > MAX_RECIPIENT_CHARS or not EMAIL_RE.fullmatch(clean_to):
        return None, "invalid recipient email"
    if not clean_subject or len(clean_subject) > MAX_SUBJECT_CHARS:
        return None, "invalid subject"
    if not clean_body or len(clean_body) > MAX_BODY_CHARS:
        return None, "invalid email body"

    return (clean_to, clean_subject, clean_body), None


def generate_confirm_token() -> str:
    """Generate a high-entropy single-use confirmation token."""
    return secrets.token_urlsafe(24)


def hash_confirm_token(token: str) -> str:
    """Return the SHA-256 hex digest of a confirmation token."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def send_smtp_email(recipient: str, subject: str, body: str) -> None:
    """Send an email via SMTP over TLS using environment credentials."""
    host = os.environ.get("SMTP_HOST", "").strip()
    user = os.environ.get("SMTP_USER", "").strip()
    password = os.environ.get("SMTP_PASSWORD", "").strip()
    sender = os.environ.get("SMTP_FROM", user).strip() or user

    if not host or not user or not password or not sender:
        raise EmailNotConfiguredError("SMTP credentials are not configured")

    raw_port = os.environ.get("SMTP_PORT", "587").strip()
    try:
        port = int(raw_port)
    except ValueError:
        port = 587
    if not (1 <= port <= 65535):
        port = 587

    use_tls = os.environ.get("SMTP_USE_TLS", "true").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }

    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = recipient
    msg["Subject"] = subject
    msg.set_content(body)

    context = ssl.create_default_context()
    with smtplib.SMTP(host, port, timeout=15.0) as server:
        if use_tls:
            server.starttls(context=context)
        server.login(user, password)
        server.send_message(msg)
