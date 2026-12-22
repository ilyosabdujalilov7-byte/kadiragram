"""Email OTP sender for Kadiragram via SMTP."""

from __future__ import annotations

import os
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

_PLACEHOLDERS = {
    "sizning.email@gmail.com",
    "xxxx xxxx xxxx xxxx",
    "your_email@gmail.com",
}


def _reload_env() -> None:
    load_dotenv(BASE_DIR / ".env", override=True)


def is_smtp_configured() -> bool:
    _reload_env()
    host = os.environ.get("SMTP_HOST", "").strip()
    user = os.environ.get("SMTP_USER", "").strip()
    password = os.environ.get("SMTP_PASS", "").strip().replace(" ", "")
    if not (host and user and password):
        return False
    if user.lower() in _PLACEHOLDERS or password.lower() in _PLACEHOLDERS:
        return False
    return True


def send_otp_email(to_email: str, code: str) -> dict[str, Optional[str | bool]]:
    """Send a 6-digit verification code to `to_email`."""
    clean_email = (to_email or "").strip().lower()
    clean_code = (code or "").strip()

    if "@" not in clean_email or not clean_code:
        return {
            "sent_real_email": False,
            "channel": "error",
            "error": "Email yoki kod noto'g'ri.",
        }

    _reload_env()
    if not is_smtp_configured():
        return {
            "sent_real_email": False,
            "channel": "error",
            "error": "SMTP sozlamalari kiritilmagan.",
        }

    host = os.environ.get("SMTP_HOST", "").strip()
    user = os.environ.get("SMTP_USER", "").strip()
    password = os.environ.get("SMTP_PASS", "").strip().replace(" ", "")
    sender = os.environ.get("SMTP_FROM", "").strip() or user

    try:
        port_raw = os.environ.get("SMTP_PORT", "587").strip() or "587"
        port = int(port_raw)

        msg = EmailMessage()
        msg["Subject"] = f"Kadiragram — Tasdiqlash kodi: {clean_code}"
        msg["From"] = f"Kadiragram <{sender}>"
        msg["To"] = clean_email
        msg.set_content(
            f"Salom!\n\n"
            f"Kadiragram hisobingizga kirish uchun tasdiqlash kodingiz: {clean_code}\n\n"
            f"Kod 10 daqiqa davomida amal qiladi. Agar bu so'rovni siz yubormagan bo'lsangiz, e'tibor bermang.\n"
        )
        msg.add_alternative(
            f"""
            <div style="font-family:Inter,Arial,sans-serif;max-width:460px;margin:0 auto;padding:28px;background:#0e0f18;color:#f5f5f7;border-radius:16px;">
              <div style="font-size:24px;font-weight:800;letter-spacing:-0.5px;color:#38bdf8;margin-bottom:10px;">Kadiragram</div>
              <p style="font-size:15px;color:#d4d4d8;line-height:1.5;">
                Kadiragram hisobingizga kirishni tasdiqlash uchun quyidagi 6 xonali kodni kiriting:
              </p>
              <div style="margin:22px 0;padding:16px;text-align:center;font-size:34px;font-weight:800;letter-spacing:10px;background:#1a1c2b;border:1px solid #2c3150;border-radius:12px;color:#ffffff;">
                {clean_code}
              </div>
              <p style="font-size:12px;color:#9ca3af;">
                Kod 10 daqiqa amal qiladi. Bu kodni hech kimga bermang.
              </p>
            </div>
            """,
            subtype="html",
        )

        context = ssl.create_default_context()
        if port == 465:
            with smtplib.SMTP_SSL(host, port, context=context, timeout=15) as server:
                server.login(user, password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=15) as server:
                server.ehlo()
                server.starttls(context=context)
                server.ehlo()
                server.login(user, password)
                server.send_message(msg)

        return {"sent_real_email": True, "channel": "smtp", "error": None}
    except Exception as exc:
        print(f"[KADIRAGRAM SMTP ERROR] {exc}", flush=True)
        return {"sent_real_email": False, "channel": "error", "error": str(exc)}