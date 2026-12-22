"""Outgoing email over SMTP (password reset links). Settings come from SMTP_* in the environment."""
import html
import smtplib
import socket
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

if __name__ == "__main__":                      # the test command reads .env the way the server does
    from pathlib import Path

    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from .config import settings  # noqa: E402


class MailError(Exception):
    """A sending failure, with a message a person can act on."""


def ready() -> bool:
    return bool(settings.smtp_host)


def describe() -> str:
    if not ready():
        return "off: SMTP_HOST is not set"
    return f"{settings.smtp_host}:{settings.smtp_port} as {settings.mail_from or '(no MAIL_FROM)'}"


def _explain(e: Exception) -> str:
    host = f"{settings.smtp_host}:{settings.smtp_port}"
    if isinstance(e, smtplib.SMTPAuthenticationError):
        hint = " Gmail and Outlook need an app password here, not your normal password." if "gmail" in settings.smtp_host or "office365" in settings.smtp_host or "outlook" in settings.smtp_host else ""
        return f"{host} refused SMTP_USER / SMTP_PASSWORD.{hint}"
    if isinstance(e, smtplib.SMTPSenderRefused):
        return f"{host} will not send as MAIL_FROM ({settings.mail_from}). Use the address of the SMTP account."
    if isinstance(e, smtplib.SMTPRecipientsRefused):
        return "The mail server refused the recipient address."
    if isinstance(e, smtplib.SMTPNotSupportedError):
        return f"{host} does not offer STARTTLS. Use port 465 (SSL) or 587."
    if isinstance(e, socket.gaierror):
        return f"Cannot find the mail server {settings.smtp_host}. Check SMTP_HOST."
    if isinstance(e, (TimeoutError, socket.timeout, ConnectionRefusedError)):
        return f"Cannot reach {host}. Check SMTP_HOST and SMTP_PORT (587 or 465), and that the network allows outgoing mail."
    if isinstance(e, smtplib.SMTPServerDisconnected):
        return f"{host} closed the connection. Port 465 needs SSL and 587 needs STARTTLS: check SMTP_PORT."
    return f"Sending through {host} failed: {e}"


def send(to: str, subject: str, text: str, html_body: str | None = None) -> None:
    if not ready():
        raise MailError("Email is not set up: SMTP_HOST is empty.")
    sender = settings.mail_from or settings.smtp_user
    if not sender:
        raise MailError("Set MAIL_FROM (or SMTP_USER) to the address mail is sent from.")
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, formataddr(("NDR desk", sender)), to
    msg["Message-ID"] = make_msgid(domain=sender.rsplit("@", 1)[-1])
    msg.set_content(text)
    if html_body:
        msg.add_alternative(html_body, subtype="html")
    try:
        ssl = settings.smtp_port == 465
        with (smtplib.SMTP_SSL if ssl else smtplib.SMTP)(settings.smtp_host, settings.smtp_port, timeout=20) as smtp:
            if not ssl:
                smtp.starttls()
            if settings.smtp_user:
                smtp.login(settings.smtp_user, settings.smtp_password)
            smtp.send_message(msg)
    except (OSError, smtplib.SMTPException) as e:
        raise MailError(_explain(e)) from e


def reset_email(name: str, link: str, minutes: int) -> tuple[str, str, str]:
    """Subject, plain text and HTML for a password reset link."""
    subject = "Reset your NDR desk password"
    text = (f"Hello {name},\n\nSomeone asked to reset the password for your NDR desk account. "
            f"To choose a new one, open this link within {minutes} minutes:\n\n{link}\n\n"
            "The link works once. If you did not ask for this, ignore this email: your password stays the same.\n\n— NDR desk\n")
    n, a = html.escape(name), html.escape(link, quote=True)
    body = f"""<!doctype html><html><body style="margin:0;padding:0;background:#F4F5F7">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#F4F5F7;padding:32px 12px"><tr><td align="center">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:480px;background:#FFFFFF;border:1px solid #E6E8EC;border-radius:16px;font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#14171C">
<tr><td style="padding:28px 32px 0"><table role="presentation" cellpadding="0" cellspacing="0"><tr>
<td style="width:28px;height:28px;background:#11181C;color:#FFFFFF;border-radius:8px;text-align:center;font-weight:700;font-size:14px;line-height:28px">N</td>
<td style="padding-left:10px;font-weight:700;font-size:15px">NDR desk</td></tr></table></td></tr>
<tr><td style="padding:24px 32px 0"><h1 style="margin:0 0 12px;font-size:22px;line-height:1.3;font-weight:650">Reset your password</h1>
<p style="margin:0 0 20px;font-size:15px;line-height:1.6;color:#4A5160">Hello {n}, someone asked to reset the password for your NDR desk account. Choose a new one with the button below. It works once, for {minutes} minutes.</p>
<table role="presentation" cellpadding="0" cellspacing="0"><tr><td style="background:#11181C;border-radius:10px">
<a href="{a}" style="display:inline-block;padding:12px 22px;color:#FFFFFF;text-decoration:none;font-weight:600;font-size:15px">Choose a new password</a></td></tr></table>
<p style="margin:20px 0 0;font-size:13px;line-height:1.6;color:#6B7280">Button not working? Paste this link into your browser:<br><a href="{a}" style="color:#1F5FD1;word-break:break-all">{a}</a></p></td></tr>
<tr><td style="padding:24px 32px 28px"><p style="margin:0;padding-top:16px;border-top:1px solid #E6E8EC;font-size:12.5px;line-height:1.6;color:#8A909C">If you did not ask for this, ignore this email: your password stays the same.</p></td></tr>
</table></td></tr></table></body></html>"""
    return subject, text, body


if __name__ == "__main__":
    import sys

    to = sys.argv[1] if len(sys.argv) > 1 else ""
    if "@" not in to:
        sys.exit("Usage: python -m app.mailer you@example.com   (reads SMTP_* from .env)")
    print("Mail settings:", describe())
    subject, text, body = reset_email("there", "http://127.0.0.1:8000/ops", 30)
    try:
        send(to, "NDR desk test email", "This is a test from the NDR desk. Password reset emails will look like the HTML version of this message.\n\n" + text,
             body.replace("Reset your password", "Test email").replace("Choose a new password", "Open the desk"))
    except MailError as e:
        sys.exit(f"Not sent: {e}")
    print(f"Sent a test email to {to}. If it is not in the inbox within a minute, look in spam.")
