import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from QLAlerts.app import app
from QLAlerts.mail import (
    EmailConfigurationError,
    EmailDeliveryError,
    send_uptime_email,
)


PAYLOAD_DOWN = {
    "heartbeat": {
        "monitorID": 42,
        "status": 0,
        "msg": "Connection refused",
    },
    "monitor": {
        "name": "Production API",
        "url": "https://api.example.test/health",
    },
}

PAYLOAD_UP = {
    "heartbeat": {"monitorID": 42, "status": 1, "msg": "200 - OK"},
    "monitor": {
        "name": "Production API",
        "url": "https://api.example.test/health",
    },
}


class SendGridMailTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(
            os.environ,
            {
                "SENDGRID_API_KEY": "test-key",
                "SENDGRID_FROM_EMAIL": "alerts@example.test",
                "ALERT_TO_EMAIL": "recipient@example.test",
            },
            clear=False,
        )
        self.environment.start()

    def tearDown(self):
        self.environment.stop()

    @patch("QLAlerts.mail.Mail")
    @patch("QLAlerts.mail.SendGridAPIClient")
    def test_down_notification_sends_existing_down_content(self, client, mail):
        client.return_value.send.return_value = SimpleNamespace(status_code=202)

        send_uptime_email(PAYLOAD_DOWN)

        fields = mail.call_args.kwargs
        self.assertIn("Production API", fields["html_content"])
        self.assertIn("https://api.example.test/health", fields["html_content"])
        self.assertIn("DOWN", fields["html_content"])
        self.assertIn("Connection refused", fields["plain_text_content"])
        client.assert_called_once_with("test-key")

    @patch("QLAlerts.mail.Mail")
    @patch("QLAlerts.mail.SendGridAPIClient")
    def test_up_notification_sends_recovery_content(self, client, mail):
        client.return_value.send.return_value = SimpleNamespace(status_code=202)

        send_uptime_email(PAYLOAD_UP)

        fields = mail.call_args.kwargs
        self.assertIn("UP", fields["subject"])
        self.assertIn("UP", fields["html_content"])

    def test_missing_api_key_is_handled_safely(self):
        with patch.dict(os.environ, {"SENDGRID_API_KEY": ""}, clear=False):
            with self.assertRaisesRegex(EmailConfigurationError, "SENDGRID_API_KEY"):
                send_uptime_email(PAYLOAD_DOWN)

    @patch("QLAlerts.mail.SendGridAPIClient")
    def test_invalid_api_key_response_is_rejected(self, client):
        client.return_value.send.return_value = SimpleNamespace(status_code=401)

        with self.assertRaises(EmailDeliveryError):
            send_uptime_email(PAYLOAD_DOWN)

    @patch("QLAlerts.mail.SendGridAPIClient")
    def test_sendgrid_failure_is_rejected(self, client):
        client.return_value.send.side_effect = TimeoutError("network unavailable")

        with self.assertLogs("QLAlerts.mail", level="ERROR") as logs:
            with self.assertRaises(EmailDeliveryError):
                send_uptime_email(PAYLOAD_DOWN)

        self.assertIn("timeout error", "\n".join(logs.output))

    @patch("QLAlerts.mail.SendGridAPIClient")
    def test_sendgrid_success_logs_status_and_configuration_without_secrets(self, client):
        client.return_value.send.return_value = SimpleNamespace(
            status_code=202,
            body=b"accepted",
        )

        with self.assertLogs("QLAlerts.mail", level="INFO") as logs:
            send_uptime_email(PAYLOAD_DOWN)

        output = "\n".join(logs.output)
        self.assertIn("api_key=configured", output)
        self.assertIn("from_email=configured", output)
        self.assertIn("alert_to_email=configured", output)
        self.assertIn("status_code=202", output)
        self.assertIn("response_body=accepted", output)
        self.assertNotIn("test-key", output)
        self.assertNotIn("alerts@example.test", output)

    @patch("QLAlerts.mail.SendGridAPIClient")
    def test_sendgrid_authentication_failure_logs_status_and_redacted_body(self, client):
        client.return_value.send.return_value = SimpleNamespace(
            status_code=401,
            body='{"errors":[{"message":"invalid api_key SG.secret-value"}]}',
        )

        with self.assertLogs("QLAlerts.mail", level="ERROR") as logs:
            with self.assertRaises(EmailDeliveryError):
                send_uptime_email(PAYLOAD_DOWN)

        output = "\n".join(logs.output)
        self.assertIn("authentication/permission error", output)
        self.assertIn("status_code=401", output)
        self.assertIn("<redacted-api-key>", output)
        self.assertNotIn("SG.secret-value", output)

    @patch("QLAlerts.mail.Mail")
    @patch("QLAlerts.mail.SendGridAPIClient")
    def test_null_monitor_and_heartbeat_use_test_fallbacks(self, client, mail):
        client.return_value.send.return_value = SimpleNamespace(status_code=202, body="")

        send_uptime_email({"heartbeat": None, "monitor": None, "msg": "test"})

        fields = mail.call_args.kwargs
        self.assertIn("Monitor Name not available", fields["html_content"])
        self.assertIn("Status: TEST", fields["plain_text_content"])
        self.assertIn("Message: test", fields["plain_text_content"])


class WebhookTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    @patch("QLAlerts.app.send_uptime_email")
    def test_endpoint_remains_functional_for_down_payload(self, send_email):
        response = self.client.post("/api/uptime", json=PAYLOAD_DOWN)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["success"], True)
        send_email.assert_called_once_with(PAYLOAD_DOWN)

    @patch("QLAlerts.app.send_uptime_email")
    def test_invalid_payload_is_rejected_safely(self, send_email):
        response = self.client.post("/api/uptime", json=[])

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["success"], False)
        send_email.assert_not_called()

    @patch("QLAlerts.app.send_uptime_email")
    def test_sendgrid_error_is_not_reported_as_success(self, send_email):
        send_email.side_effect = EmailDeliveryError("SendGrid email delivery failed")

        response = self.client.post("/api/uptime", json=PAYLOAD_DOWN)

        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.get_json()["success"], False)


if __name__ == "__main__":
    unittest.main()
