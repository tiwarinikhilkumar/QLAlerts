import os
import re

from dotenv import load_dotenv


load_dotenv()


SENDER_NAME = os.environ.get("SENDER_NAME", "QuadLabs Monitoring").strip()


def get_recipients():
    recipients = []
    seen = set()

    alert_to_email = os.environ.get("ALERT_TO_EMAIL", "")

    for address in re.split(r"[,;\n]+", alert_to_email):
        normalized = address.strip().strip("<>")
        key = normalized.lower()

        if normalized and key not in seen:
            recipients.append(normalized)
            seen.add(key)

    return recipients


def get_sendgrid_config():
    """Return SendGrid settings resolved from the process environment."""
    return {
        "api_key": os.environ.get("SENDGRID_API_KEY", "").strip(),
        "from_email": os.environ.get("SENDGRID_FROM_EMAIL", "").strip(),
    }


def validate_mail_config():
    missing = []

    settings = get_sendgrid_config()
    if not settings["api_key"]:
        missing.append("SENDGRID_API_KEY")
    if not settings["from_email"]:
        missing.append("SENDGRID_FROM_EMAIL")
    if not get_recipients():
        missing.append("ALERT_TO_EMAIL")

    if missing:
        raise RuntimeError(
            "Missing mail configuration: " + ", ".join(missing)
        )
