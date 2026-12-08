import json
import logging
import os

from flask import Flask, jsonify, render_template, request

from QLAlerts.mail import (
    EmailConfigurationError,
    EmailDeliveryError,
    send_uptime_email,
)


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

app = Flask(__name__)


def _dict_value(value):
    return value if isinstance(value, dict) else {}


def _log_webhook_summary(data):
    payload = _dict_value(data)
    heartbeat = _dict_value(payload.get("heartbeat"))
    monitor = _dict_value(payload.get("monitor"))

    logger.info(
        "Webhook summary: monitor_id=%s monitor_name=%s monitor_url=%s status=%s message=%s remote_addr=%s",
        heartbeat.get("monitorID") or monitor.get("id") or "N/A",
        monitor.get("name") or payload.get("monitor_name") or payload.get("name") or "N/A",
        monitor.get("url") or payload.get("url") or "N/A",
        heartbeat.get("status", payload.get("status", "N/A")),
        heartbeat.get("msg") or payload.get("msg") or payload.get("message") or "N/A",
        request.headers.get("X-Forwarded-For", request.remote_addr),
    )


@app.get("/")
def index():
    return jsonify({"success": True, "message": "QLAlerts is running"}), 200


@app.get("/health")
def health():
    return jsonify({"status": "ok"}), 200


@app.get("/up")
def up_page():
    return render_template("up.html"), 200


@app.get("/down")
def down_page():
    return render_template("down.html"), 200


@app.route("/api/uptime", methods=["GET", "POST"])
def uptime():
    if request.method == "GET":
        return jsonify({
            "success": True,
            "message": "Send uptime webhooks with POST",
        }), 200

    try:
        data = request.get_json(silent=True)

        if data is None:
            raw_body = request.get_data(as_text=True).strip()
            if raw_body:
                try:
                    data = json.loads(raw_body)
                except json.JSONDecodeError:
                    data = None

        if data is None:
            form_data = request.form.to_dict() or {}
            if len(form_data) == 1:
                only_key = next(iter(form_data))
                try:
                    data = json.loads(only_key)
                except json.JSONDecodeError:
                    data = form_data
            else:
                data = form_data

        if not isinstance(data, dict) or not data:
            return jsonify({
                "success": False,
                "error": "Invalid webhook payload",
            }), 400

        logger.info("=" * 80)
        logger.info("Webhook received")
        logger.info(json.dumps(data, indent=4, default=str))
        _log_webhook_summary(data)
        logger.info("=" * 80)

        send_uptime_email(data)

        return jsonify({
            "success": True,
            "message": "Webhook received",
        }), 200

    except (EmailConfigurationError, EmailDeliveryError) as ex:
        logger.error("Webhook email delivery failed: %s", ex)
        return jsonify({
            "success": False,
            "error": str(ex),
        }), 500
    except Exception:
        logger.exception("Webhook processing failed")

        return jsonify({
            "success": False,
            "error": "Webhook processing failed",
        }), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")))
