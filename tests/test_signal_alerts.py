from __future__ import annotations

import json

from price_monitor.services.procurement_signal import INSUFFICIENT, REQUEST_QUOTES, WAIT
from price_monitor.services.signal_alerts import SignalAlerts, format_signal_email


def _signal(product: str, value: str, change: float | None = 1.0) -> dict:
    return {
        "product": product,
        "signal": value,
        "reason": f"{product} reason for {value}.",
        "forecast_change_pct": change,
        "horizon": 7,
        "horizon_unit": "days",
    }


class Harness:
    def __init__(self, tmp_path, signals: dict[str, str]):
        self.signals = signals
        self.sent: list[tuple[tuple[str, ...], str, str]] = []
        self.clock = [0.0]
        self.fail = False
        self.state_path = tmp_path / "state.json"

    def compute(self, _database):
        return {"signals": {product: _signal(product, value) for product, value in self.signals.items()}}

    def send(self, recipients, subject, body):
        if self.fail:
            raise OSError("SMTP down")
        self.sent.append((recipients, subject, body))

    def alerts(self) -> SignalAlerts:
        return SignalAlerts(
            None,
            recipients=("buyer@example.com",),
            interval_minutes=30,
            state_path=self.state_path,
            send=self.send,
            compute=self.compute,
            monotonic=lambda: self.clock[0],
            first_delay_seconds=0,
        )


def test_first_check_sends_current_advice_then_only_changes(tmp_path):
    harness = Harness(tmp_path, {"gasoil": WAIT, "brent": REQUEST_QUOTES, "bitume": INSUFFICIENT})
    alerts = harness.alerts()

    assert alerts.maybe_check()
    recipients, subject, body = harness.sent[0]
    assert recipients == ("buyer@example.com",)
    assert "Gasoil (diesel): WAIT" in subject and "Brent crude: BUY NOW" in subject
    assert "Bitumen" not in subject  # not enough data never triggers an email
    assert "now active" in body
    assert "- Bitumen: NOT ENOUGH DATA" in body

    # Not due yet, then due but nothing changed: no new email.
    harness.clock[0] = 30 * 60 - 1
    assert not alerts.maybe_check()
    harness.clock[0] = 30 * 60
    assert not alerts.maybe_check()
    assert len(harness.sent) == 1

    harness.signals["gasoil"] = REQUEST_QUOTES
    harness.clock[0] += 30 * 60
    assert alerts.maybe_check()
    _, subject, body = harness.sent[1]
    assert subject == "Price Monitor | Gasoil (diesel): BUY NOW"
    assert "GASOIL (DIESEL): BUY NOW (was WAIT)" in body
    assert "Expected price change: +1.0% over 7 days." in body
    assert "now active" not in body


def test_insufficient_data_keeps_last_advice(tmp_path):
    harness = Harness(tmp_path, {"gasoil": WAIT})
    alerts = harness.alerts()
    assert alerts.maybe_check()

    harness.signals["gasoil"] = INSUFFICIENT
    harness.clock[0] += 30 * 60
    assert not alerts.maybe_check()

    # Back to the same advice after a data gap: still no email.
    harness.signals["gasoil"] = WAIT
    harness.clock[0] += 30 * 60
    assert not alerts.maybe_check()
    assert len(harness.sent) == 1


def test_restart_does_not_repeat_and_failed_send_is_retried(tmp_path):
    harness = Harness(tmp_path, {"brent": WAIT})
    assert harness.alerts().maybe_check()
    assert json.loads(harness.state_path.read_text())["brent"]["signal"] == WAIT

    # A new process with the same saved state sends nothing.
    assert not harness.alerts().maybe_check()

    harness.signals["brent"] = REQUEST_QUOTES
    harness.fail = True
    alerts = harness.alerts()
    assert not alerts.maybe_check()
    assert json.loads(harness.state_path.read_text())["brent"]["signal"] == WAIT

    harness.fail = False
    harness.clock[0] += 30 * 60
    assert alerts.maybe_check()
    assert harness.sent[-1][1] == "Price Monitor | Brent crude: BUY NOW"


def test_email_explains_both_kinds_of_advice():
    signals = {"gasoil": _signal("gasoil", REQUEST_QUOTES, change=None)}
    subject, body = format_signal_email([("gasoil", None, signals["gasoil"])], signals)
    assert subject == "Price Monitor | Gasoil (diesel): BUY NOW"
    assert "Expected price change" not in body
    assert "BUY NOW: prices are expected to rise" in body
    assert "WAIT: no significant rise is expected" in body
    assert "not\nfinancial advice" in body


def test_paused_alerts_send_nothing_until_resumed(tmp_path):
    from price_monitor.services.signal_alerts import set_paused, signal_alert_status

    harness = Harness(tmp_path, {"gasoil": WAIT})
    set_paused(True, harness.state_path)
    assert signal_alert_status(harness.state_path)["paused"] is True
    alerts = harness.alerts()
    assert not alerts.maybe_check()
    assert harness.sent == []

    status = set_paused(False, harness.state_path)
    assert status["paused"] is False
    harness.clock[0] += 30 * 60
    assert alerts.maybe_check()
    # Pausing never counted as a first email, so the welcome text is still shown.
    assert "now active" in harness.sent[0][2]
    status = signal_alert_status(harness.state_path)
    assert status["emailed_advice"] == {"gasoil": WAIT}
    assert status["last_sent_at"]


def test_mailer_explains_a_rejected_gmail_login(monkeypatch):
    import smtplib

    from price_monitor.services import mailer

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self, context):
            pass

        def login(self, user, password):
            if password != "good":
                raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed")

        def send_message(self, message):
            pass

    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    mailer.reset_email_health()
    settings = dict(host="smtp.gmail.com", port=587, user="me@gmail.com", sender="me@gmail.com",
                    use_tls=True, recipients=["you@example.com"], subject="s", body="b")

    try:
        mailer.send_smtp(password="12345678", **settings)
    except mailer.EmailDeliveryError as exc:
        assert "16-letter app password" in str(exc)
    else:
        raise AssertionError("a rejected login must raise")
    health = mailer.email_health()
    assert health["status"] == "failing" and "rejected the login" in health["problem"]

    mailer.send_smtp(password="good", **settings)
    assert mailer.email_health()["status"] == "ok"
    mailer.reset_email_health()
