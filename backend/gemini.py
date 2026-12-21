import json
import os
import urllib.error
import urllib.request


def send_otp_email(to_email: str, otp_code: str) -> dict:
    api_key = os.getenv("RESEND_API_KEY", "").strip()
    email_from = os.getenv("EMAIL_FROM", "onboarding@resend.dev").strip()

    if not api_key:
        return {
            "ok": False,
            "channel": "error",
            "error": "RESEND_API_KEY topilmadi",
        }

    payload = {
        "from": email_from,
        "to": [to_email],
        "subject": "Kadiragram tasdiqlash kodi",
        "html": f"<p>Sizning tasdiqlash kodingiz: <b>{otp_code}</b></p>",
    }

    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "kadiragram-render/1.0",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read().decode("utf-8", errors="ignore")
            if resp.status not in (200, 201, 202):
                return {
                    "ok": False,
                    "channel": "error",
                    "error": f"Resend xatosi ({resp.status}): {body}",
                }
            return {
                "ok": True,
                "channel": "resend",
                "response": body,
            }
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="ignore")
        return {
            "ok": False,
            "channel": "error",
            "error": f"Resend HTTP {e.code}: {body}",
        }
    except Exception as e:
        return {
            "ok": False,
            "channel": "error",
            "error": str(e),
        }