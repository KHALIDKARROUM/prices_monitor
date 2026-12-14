"""Email the buy/wait advice when a product's quote-timing signal changes.

The advice comes from the quote-timing signal (procurement_signal): BUY NOW
when prices are expected to rise past the trigger or a supplier quote is
expiring, WAIT otherwise. "Not enough data" never sends an email, so a short
data outage cannot cause a flood of messages. The last advice emailed for each
product is kept on disk, so a restart does not repeat it.
"""

from __future__ import annotations

import argparse
import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ..config import DEMO_MODE, SIGNAL_CHECK_MINUTES, SIGNAL_EMAIL_TO, SIGNAL_STATE_PATH
from ..database import DatabaseBackend
from ..observability import logger, metrics
from .mailer import send_email
from .procurement_signal import INSUFFICIENT, PRODUCTS, REQUEST_QUOTES, WAIT, build_procurement_signals

ACTIONABLE = (REQUEST_QUOTES, WAIT)
# Let the first collections finish before the first check after start-up.
FIRST_CHECK_DELAY_SECONDS = 120

# Keys of the state file that are settings, not products.
PAUSED_KEY = "_paused"
LAST_SENT_KEY = "_last_sent_at"
_STATE_LOCK = threading.RLock()

PRODUCT_NAMES = {"gasoil": "Gasoil (diesel)", "brent": "Brent crude", "bitume": "Bitumen"}
ADVICE = {REQUEST_QUOTES: "BUY NOW", WAIT: "WAIT", INSUFFICIENT: "NOT ENOUGH DATA"}


def compute_signals(database: DatabaseBackend) -> dict[str, Any]:
    from .forecasting import build_forecast

    forecast = build_forecast(database)
    quotes = {product: database.quotes(product=product, page_size=100)["items"] for product in PRODUCTS}
    return build_procurement_signals(forecast, quotes)


def _change_text(signal: dict[str, Any]) -> str:
    change = signal.get("forecast_change_pct")
    if change is None or not signal.get("horizon"):
        return ""
    unit = "months" if signal.get("horizon_unit") == "months" else "days"
    return f"Expected price change: {change:+.1f}% over {signal['horizon']} {unit}."


def format_signal_email(
    changes: list[tuple[str, str | None, dict[str, Any]]], signals: dict[str, dict[str, Any]], *, first: bool = False,
) -> tuple[str, str]:
    """Build the subject and plain-text body for a set of advice changes."""
    headline = "; ".join(f"{PRODUCT_NAMES[product]}: {ADVICE[signal['signal']]}" for product, _, signal in changes)
    subject = f"Price Monitor | {headline}"
    lines = ["Price Monitor - Buy / wait advice", ""]
    if first:
        lines += ["Buy/wait emails are now active. This is the current advice; you will get", "another email each time it changes.", ""]
    for product, previous, signal in changes:
        title = f"{PRODUCT_NAMES[product].upper()}: {ADVICE[signal['signal']]}"
        if previous:
            title += f" (was {ADVICE[previous]})"
        lines += [title, signal["reason"]]
        change = _change_text(signal)
        if change:
            lines.append(change)
        lines.append("")
    lines.append("Current advice for every product")
    for product in PRODUCTS:
        signal = signals.get(product)
        if signal:
            lines.append(f"- {PRODUCT_NAMES[product]}: {ADVICE[signal['signal']]}")
    lines += [
        "",
        "What the advice means",
        "BUY NOW: prices are expected to rise by at least the trigger, or your supplier",
        "quote is about to expire. Request or refresh supplier quotes and buy now.",
        "WAIT: no significant rise is expected. There is no need to buy yet.",
        "",
        "This is an automated indicator based on Price Monitor's forecast. It is not",
        "financial advice or a supplier price: check your supplier quotes before buying.",
    ]
    return subject, "\n".join(lines)


class SignalAlerts:
    """Check the advice every interval and email the products whose advice changed."""

    def __init__(
        self,
        database: DatabaseBackend,
        *,
        recipients: tuple[str, ...] = SIGNAL_EMAIL_TO,
        interval_minutes: int = SIGNAL_CHECK_MINUTES,
        state_path: Path = SIGNAL_STATE_PATH,
        send: Callable[[tuple[str, ...], str, str], None] = send_email,
        compute: Callable[[DatabaseBackend], dict[str, Any]] = compute_signals,
        monotonic: Callable[[], float] = time.monotonic,
        first_delay_seconds: float = FIRST_CHECK_DELAY_SECONDS,
    ) -> None:
        self.database = database
        self.recipients = recipients
        self.interval_seconds = interval_minutes * 60
        self.state_path = Path(state_path)
        self.send = send
        self.compute = compute
        self.monotonic = monotonic
        self.next_due = self.monotonic() + first_delay_seconds

    def load_state(self) -> dict[str, Any] | None:
        return load_state(self.state_path)

    def save_state(self, state: dict[str, Any]) -> None:
        save_state(self.state_path, state)

    def maybe_check(self) -> bool:
        """Run a check when due. Returns True when an email was sent."""
        current = self.monotonic()
        if current < self.next_due:
            return False
        self.next_due = current + self.interval_seconds
        try:
            return self.check()
        except Exception as exc:
            metrics.increment("price_monitor_signal_notifications_total", labels={"status": "error"})
            logger.error("Buy/wait advice email failed", extra={"event": "signal_alert_failed", "error": str(exc)})
            return False

    def check(self) -> bool:
        if (self.load_state() or {}).get(PAUSED_KEY):
            return False
        signals = self.compute(self.database)["signals"]
        with _STATE_LOCK:
            return self._email_changes(signals)

    def _email_changes(self, signals: dict[str, dict[str, Any]]) -> bool:
        stored = self.load_state()
        state = dict(stored or {})
        if state.get(PAUSED_KEY):
            return False
        changes: list[tuple[str, str | None, dict[str, Any]]] = []
        for product in PRODUCTS:
            signal = signals.get(product)
            if not signal or signal["signal"] not in ACTIONABLE:
                continue
            previous = (state.get(product) or {}).get("signal")
            if previous != signal["signal"]:
                changes.append((product, previous, signal))
        if not changes:
            return False
        first = not any(product in state for product in PRODUCTS)
        subject, body = format_signal_email(changes, signals, first=first)
        self.send(self.recipients, subject, body)
        # Saved only after the email went out, so a failed send is retried.
        sent_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for product, _, signal in changes:
            state[product] = {"signal": signal["signal"], "since": sent_at}
        state[LAST_SENT_KEY] = sent_at
        self.save_state(state)
        metrics.increment("price_monitor_signal_notifications_total", labels={"status": "success"})
        logger.info(
            "Buy/wait advice email sent",
            extra={"event": "signal_alert_sent", "products": [product for product, _, _ in changes]},
        )
        return True


def load_state(path: Path = SIGNAL_STATE_PATH) -> dict[str, Any] | None:
    try:
        state = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        logger.warning("Unreadable signal alert state; starting again", extra={"event": "signal_alert_state_invalid"})
        return None
    return state if isinstance(state, dict) else None


def save_state(path: Path, state: dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, indent=2), encoding="utf-8")
    temporary.replace(path)


def signal_alert_status(path: Path = SIGNAL_STATE_PATH) -> dict[str, Any]:
    """What the Alerts page shows about buy/wait emails."""
    state = load_state(path) or {}
    return {
        "configured": bool(SIGNAL_EMAIL_TO) and not DEMO_MODE,
        "recipients": list(SIGNAL_EMAIL_TO),
        "paused": bool(state.get(PAUSED_KEY)),
        "last_sent_at": state.get(LAST_SENT_KEY),
        "interval_minutes": SIGNAL_CHECK_MINUTES,
        "emailed_advice": {
            product: state[product]["signal"] for product in PRODUCTS if isinstance(state.get(product), dict)
        },
    }


def set_paused(paused: bool, path: Path = SIGNAL_STATE_PATH) -> dict[str, Any]:
    with _STATE_LOCK:
        state = load_state(path) or {}
        if paused:
            state[PAUSED_KEY] = True
        else:
            state.pop(PAUSED_KEY, None)
        save_state(path, state)
    return signal_alert_status(path)


def build_test_email(signals: dict[str, dict[str, Any]]) -> tuple[str, str]:
    """The subject and body of a test email with the current advice."""
    changes = [(product, None, signals[product]) for product in PRODUCTS if product in signals]
    subject, body = format_signal_email(changes, signals)
    return subject.replace("Price Monitor |", "Price Monitor | Test |", 1), body


def send_test_email(signals: dict[str, dict[str, Any]]) -> str:
    """Email the current advice now, whatever was sent before. Returns the subject."""
    if not SIGNAL_EMAIL_TO:
        raise RuntimeError("Set PRICE_MONITOR_SIGNAL_EMAIL_TO in .env to receive buy/wait emails.")
    subject, body = build_test_email(signals)
    send_email(SIGNAL_EMAIL_TO, subject, body)
    return subject


def signal_alerts_for(database: DatabaseBackend) -> SignalAlerts | None:
    """The alert checker when buy/wait emails are configured, else None."""
    if not SIGNAL_EMAIL_TO or DEMO_MODE:
        return None
    return SignalAlerts(database)


def main() -> int:
    parser = argparse.ArgumentParser(description="Email the current buy/wait advice now, as a test.")
    parser.add_argument("--dry-run", action="store_true", help="print the email instead of sending it")
    args = parser.parse_args()

    from ..database import create_database

    database = create_database()
    signals = compute_signals(database)["signals"]
    subject, body = build_test_email(signals)
    if args.dry_run or not SIGNAL_EMAIL_TO:
        print(f"Subject: {subject}\n\n{body}")
        if not SIGNAL_EMAIL_TO:
            print("\nPRICE_MONITOR_SIGNAL_EMAIL_TO is not set, so nothing was sent.")
        return 0
    send_test_email(signals)
    print(f"Sent \"{subject}\" to {', '.join(SIGNAL_EMAIL_TO)}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
