"""Optional SMTP e-mail. Nothing is sent (and nothing pretends to be sent) unless MAIL_* is configured."""
import smtplib
from email.message import EmailMessage

from flask import current_app


def mail_configured():
    c = current_app.config
    return bool(c.get("MAIL_SERVER") and c.get("MAIL_FROM"))


def send_mail(to, subject, body):
    """Return True when the message was handed to the SMTP server."""
    if not mail_configured():
        return False
    c = current_app.config
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = c["MAIL_FROM"], to, subject
    msg.set_content(body)
    try:
        with smtplib.SMTP(c["MAIL_SERVER"], c["MAIL_PORT"], timeout=15) as smtp:
            if c["MAIL_USE_TLS"]:
                smtp.starttls()
            if c["MAIL_USERNAME"]:
                smtp.login(c["MAIL_USERNAME"], c["MAIL_PASSWORD"])
            smtp.send_message(msg)
        return True
    except Exception:  # noqa: BLE001
        current_app.logger.exception("E-mail delivery failed")
        return False
