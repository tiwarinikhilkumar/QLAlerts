import logging
import re
import socket
from datetime import datetime
from html import escape

from sendgrid import SendGridAPIClient
from sendgrid.helpers.mail import Mail

from QLAlerts.config import get_recipients, get_sendgrid_config, validate_mail_config


logger = logging.getLogger(__name__)

_MAX_SENDGRID_BODY_LOG_LENGTH = 2000


def _safe_log_value(value, limit=_MAX_SENDGRID_BODY_LOG_LENGTH):
    """Return a bounded response value with credential-like data redacted."""
    if value is None:
        return ""
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    else:
        value = str(value)

    value = re.sub(
        r"(?i)(authorization|api[_ -]?key|access[_ -]?token|password|secret)"
        r"(\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|[^,\s}\]]+)",
        r"\1\2<redacted>",
        value,
    )
    value = re.sub(r"(?i)Bearer\s+\S+", "Bearer <redacted>", value)
    value = re.sub(r"\bSG\.[A-Za-z0-9._-]+\b", "<redacted-api-key>", value)
    return value[:limit]


def _exception_status_code(exc):
    status_code = getattr(exc, "status_code", None)
    if status_code is None:
        status_code = getattr(exc, "status", None)
    return status_code


def _exception_response_body(exc):
    body = getattr(exc, "body", None)
    if body is None:
        response = getattr(exc, "response", None)
        body = getattr(response, "body", None) if response is not None else None
    return _safe_log_value(body)


def _is_timeout_error(exc):
    return isinstance(exc, (TimeoutError, socket.timeout)) or "timeout" in type(exc).__name__.lower()


def _is_network_error(exc):
    name = type(exc).__name__.lower()
    return isinstance(exc, (ConnectionError, OSError)) or any(
        marker in name for marker in ("connection", "network", "connect")
    )


def _log_sendgrid_exception(exc):
    status_code = _exception_status_code(exc)
    body = _exception_response_body(exc)
    exception_type = type(exc).__name__

    if status_code in (401, 403):
        category = "authentication/permission"
    elif _is_timeout_error(exc):
        category = "timeout"
    elif _is_network_error(exc):
        category = "network"
    elif status_code is not None:
        category = "api"
    else:
        category = "unexpected"

    logger.error(
        "SendGrid %s error: exception_type=%s status_code=%s response_body=%s",
        category,
        exception_type,
        status_code or "unknown",
        body or "<empty>",
    )


class EmailConfigurationError(RuntimeError):
    """Raised when required SendGrid settings are missing."""


class EmailDeliveryError(RuntimeError):
    """Raised when SendGrid cannot accept the email."""


def _as_dict(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                return item
    return {}


def _value(data, *keys, default="N/A"):
    for key in keys:
        value = data.get(key)
        if value not in (None, ""):
            return value
    return default


def _status_text(status):
    if isinstance(status, str):
        normalized = status.strip().lower()
    else:
        normalized = status

    if normalized in (1, "1", True, "up", "online", "healthy", "ok", "success"):
        return "UP", "#28a745"
    if normalized in (
        0,
        "0",
        False,
        "down",
        "offline",
        "unhealthy",
        "failed",
        "failure",
        "error",
        "critical",
        "alert",
        "unavailable",
    ):
        return "DOWN", "#dc3545"
    return "TEST", "#ff9800"


def send_uptime_email(data):
    data = _as_dict(data)
    if not data:
        raise ValueError("Invalid webhook payload")

    settings = get_sendgrid_config()
    recipients = get_recipients()
    logger.info(
        "SendGrid configuration: api_key=%s from_email=%s alert_to_email=%s recipient_count=%s",
        "configured" if settings["api_key"] else "not configured",
        "configured" if settings["from_email"] else "not configured",
        "configured" if recipients else "not configured",
        len(recipients),
    )

    try:
        validate_mail_config()
    except RuntimeError as exc:
        raise EmailConfigurationError(str(exc)) from exc

    heartbeat = _as_dict(data.get("heartbeat"))
    monitor = _as_dict(data.get("monitor"))

    if not data:
        logger.warning("Webhook payload was empty or not a JSON object; sending fallback alert")

    monitor_name = _value(
        monitor,
        "name",
        "friendly_name",
        default=_value(
            data,
            "monitor_name",
            "name",
            "site",
            "service",
            "host",
            default="Monitor Name not available",
        ),
    )
    monitor_url = _value(
        monitor,
        "url",
        "hostname",
        default=_value(data, "url", "target", "endpoint", "hostname", default="N/A"),
    )
    status = heartbeat.get("status", data.get("status", data.get("state")))
    message = _value(
        heartbeat,
        "msg",
        "message",
        "error",
        default=_value(data, "msg", "message", "error", "reason", default="No Message"),
    )

    status_text, color = _status_text(status)

    alert_time = datetime.now().strftime("%d-%b-%Y %I:%M:%S %p")
    subject = f"QuadLabs Monitoring Alert - {monitor_name} - {status_text}"

    safe_monitor_name = escape(str(monitor_name))
    safe_monitor_url = escape(str(monitor_url))
    safe_status_text = escape(status_text)
    safe_alert_time = escape(alert_time)
    safe_message = escape(str(message))

    html = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
</head>
<body style="margin:0;padding:0;background:#f2f4f8;font-family:Segoe UI,Arial,sans-serif;">
    <table width="100%" cellpadding="20" cellspacing="0">
        <tr>
            <td align="center">
                <table width="700" cellpadding="0" cellspacing="0" style="background:#ffffff;border-radius:8px;overflow:hidden;border:1px solid #dcdcdc;">
                    <tr>
                        <td style="background:{color};color:white;padding:20px;font-size:26px;font-weight:bold;">
                            QuadLabs Monitoring Alert
                        </td>
                    </tr>
                    <tr>
                        <td style="padding:25px;">
                            <table width="100%" cellpadding="8" cellspacing="0">
                                <tr>
                                    <td width="180"><b>Monitor Name</b></td>
                                    <td>{safe_monitor_name}</td>
                                </tr>
                                <tr>
                                    <td><b>Status</b></td>
                                    <td style="color:{color};font-weight:bold;">{safe_status_text}</td>
                                </tr>
                                <tr>
                                    <td><b>URL</b></td>
                                    <td>{safe_monitor_url}</td>
                                </tr>
                                <tr>
                                    <td><b>Alert Time</b></td>
                                    <td>{safe_alert_time}</td>
                                </tr>
                                <tr>
                                    <td><b>Message</b></td>
                                    <td>{safe_message}</td>
                                </tr>
                            </table>
                        </td>
                    </tr>
                    <tr>
                        <td style="background:#f8f8f8;padding:15px;font-size:12px;color:#666;text-align:center;">
                            This is an automated notification generated by <b>QuadLabs Monitoring Platform</b>
                        </td>
                    </tr>
                </table>
            </td>
        </tr>
    </table>
</body>
</html>
"""

    plain_text = "\n".join([
        "QuadLabs Monitoring Alert",
        f"Monitor Name: {monitor_name}",
        f"Status: {status_text}",
        f"URL: {monitor_url}",
        f"Alert Time: {alert_time}",
        f"Message: {message}",
    ])
    message = Mail(
        from_email=settings["from_email"],
        to_emails=recipients,
        subject=subject,
        plain_text_content=plain_text,
        html_content=html,
    )

    try:
        logger.info("Sending uptime email to %s recipient(s)", len(recipients))
        response = SendGridAPIClient(settings["api_key"]).send(message)
    except Exception as exc:
        _log_sendgrid_exception(exc)
        raise EmailDeliveryError("SendGrid email delivery failed") from exc

    status_code = getattr(response, "status_code", None)
    response_body = _safe_log_value(getattr(response, "body", None))
    logger.info(
        "SendGrid response: status_code=%s response_body=%s",
        status_code or "unknown",
        response_body or "<empty>",
    )
    if status_code in (401, 403):
        logger.error(
            "SendGrid authentication/permission error: status_code=%s response_body=%s",
            status_code,
            response_body or "<empty>",
        )
    if status_code is None or not 200 <= status_code < 300:
        logger.error(
            "SendGrid API error: status_code=%s response_body=%s",
            status_code or "unknown",
            response_body or "<empty>",
        )
        raise EmailDeliveryError(
            f"SendGrid rejected the email (HTTP {status_code or 'unknown'})"
        )
