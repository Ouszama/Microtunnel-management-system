"""Sending email from a company mailbox.

Configured only through environment variables or the env file (never in code). Two ways:

  SMTP (Gmail, Outlook.com, a mail server, or Microsoft 365 if SMTP AUTH is allowed):
    MTMS_MAIL_MODE=smtp
    MTMS_SMTP_HOST=smtp.office365.com
    MTMS_SMTP_PORT=587
    MTMS_SMTP_USER=you@example.com
    MTMS_SMTP_PASSWORD=<app password>
    MTMS_MAIL_FROM=you@example.com

  Microsoft Graph (Microsoft 365 with an app registration):
    MTMS_MAIL_MODE=graph
    MTMS_GRAPH_TENANT=<tenant id>
    MTMS_GRAPH_CLIENT_ID=<application id>
    MTMS_GRAPH_CLIENT_SECRET=<secret>
    MTMS_MAIL_FROM=you@example.com
"""
from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import smtplib
import ssl
import urllib.parse
import urllib.request
from email.message import EmailMessage
from pathlib import Path


def mail_mode() -> str | None:
    mode = (os.getenv("MTMS_MAIL_MODE") or "").strip().lower()
    if mode == "smtp" and os.getenv("MTMS_SMTP_HOST") and os.getenv("MTMS_MAIL_FROM"):
        return "smtp"
    if mode == "graph" and all(os.getenv(k) for k in ("MTMS_GRAPH_TENANT", "MTMS_GRAPH_CLIENT_ID",
                                                       "MTMS_GRAPH_CLIENT_SECRET", "MTMS_MAIL_FROM")):
        return "graph"
    return None


def send_mail(to: str, subject: str, text_body: str, html_body: str,
              attachments: list[Path] | None = None, cc: list[str] | None = None) -> None:
    """Raises RuntimeError with a readable reason if the mail could not be sent.
    `to` may hold several addresses separated by commas or semicolons."""
    mode = mail_mode()
    if mode is None:
        raise RuntimeError("Email sending is not set up yet (MTMS_MAIL_MODE)")
    sender = os.environ["MTMS_MAIL_FROM"]
    recipients = [a.strip() for a in re.split(r"[;,]", to) if a.strip()]
    copies = [a.strip() for a in (cc or []) if a.strip()]
    attachments = [Path(a) for a in (attachments or [])]
    if mode == "smtp":
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = sender, ", ".join(recipients), subject
        if copies:
            message["Cc"] = ", ".join(copies)
        message.set_content(text_body)
        message.add_alternative(html_body, subtype="html")
        for path in attachments:
            kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            main, sub = kind.split("/", 1)
            message.add_attachment(path.read_bytes(), maintype=main, subtype=sub, filename=path.name)
        port = int(os.getenv("MTMS_SMTP_PORT") or 587)
        try:
            if port == 465:
                server = smtplib.SMTP_SSL(os.environ["MTMS_SMTP_HOST"], port, timeout=30, context=ssl.create_default_context())
            else:
                server = smtplib.SMTP(os.environ["MTMS_SMTP_HOST"], port, timeout=30)
                server.starttls(context=ssl.create_default_context())
            with server:
                if os.getenv("MTMS_SMTP_USER"):
                    server.login(os.environ["MTMS_SMTP_USER"], os.getenv("MTMS_SMTP_PASSWORD", ""))
                server.send_message(message)
        except (smtplib.SMTPException, OSError) as exc:
            raise RuntimeError(f"The mail server refused: {str(exc)[:200]}") from exc
        return
    # Microsoft Graph: client-credentials token, then /users/{sender}/sendMail
    try:
        token_request = urllib.request.Request(
            f"https://login.microsoftonline.com/{os.environ['MTMS_GRAPH_TENANT']}/oauth2/v2.0/token",
            data=urllib.parse.urlencode({
                "client_id": os.environ["MTMS_GRAPH_CLIENT_ID"], "client_secret": os.environ["MTMS_GRAPH_CLIENT_SECRET"],
                "scope": "https://graph.microsoft.com/.default", "grant_type": "client_credentials"}).encode())
        with urllib.request.urlopen(token_request, timeout=30) as response:
            access = json.load(response)["access_token"]
        body = {"message": {
            "subject": subject, "body": {"contentType": "HTML", "content": html_body},
            "toRecipients": [{"emailAddress": {"address": a}} for a in recipients],
            "ccRecipients": [{"emailAddress": {"address": a}} for a in copies],
            "attachments": [{"@odata.type": "#microsoft.graph.fileAttachment", "name": p.name,
                             "contentType": mimetypes.guess_type(p.name)[0] or "application/octet-stream",
                             "contentBytes": base64.b64encode(p.read_bytes()).decode()} for p in attachments]},
            "saveToSentItems": True}
        send_request = urllib.request.Request(
            f"https://graph.microsoft.com/v1.0/users/{urllib.parse.quote(sender)}/sendMail",
            data=json.dumps(body).encode(), headers={"Authorization": f"Bearer {access}", "Content-Type": "application/json"})
        urllib.request.urlopen(send_request, timeout=30).close()
    except (urllib.error.URLError, KeyError, ValueError) as exc:
        detail = exc.read().decode(errors="replace")[:200] if isinstance(exc, urllib.error.HTTPError) else str(exc)[:200]
        raise RuntimeError(f"Microsoft 365 refused: {detail}") from exc
