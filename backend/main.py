@app.post("/api/auth/request-otp")
def request_otp(payload: OtpRequest):
    email = payload.email.strip().lower()
    now = datetime.now(timezone.utc)
    expires = now + timedelta(minutes=10)
    code = f"{secrets.randbelow(900000) + 100000}"
    code_hash = _hash_otp_code(email, code)

    with get_db() as conn:
        existing = conn.execute("SELECT id, password_hash FROM users WHERE email = ?", (email,)).fetchone()
        if existing:
            if not verify_password(payload.password, existing["password_hash"]):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Bu email uchun kiritilgan parol noto'g'ri.",
                )
            pending_pw_hash = ""
        else:
            pending_pw_hash = hash_password(payload.password)

        conn.execute("UPDATE email_otp_codes SET is_used = 1 WHERE email = ? AND is_used = 0", (email,))
        conn.execute(
            """
            INSERT INTO email_otp_codes (email, code_hash, pending_password_hash, attempts, is_used, expires_at, created_at)
            VALUES (?, ?, ?, 0, 0, ?, ?)
            """,
            (email, code_hash, pending_pw_hash, expires.isoformat(), now.isoformat()),
        )

    mail_result = send_otp_email(email, code)
    if not isinstance(mail_result, dict):
        mail_result = {"ok": bool(mail_result), "channel": "resend" if mail_result else "error"}

    if mail_result.get("channel") == "error" or mail_result.get("ok") is False:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Email yuborishda xatolik: {mail_result.get('error', 'nomaʼlum xato')}",
        )

    sent_real = bool(mail_result.get("sent_real_email", mail_result.get("ok", True)))
    response: dict[str, Any] = {
        "ok": True,
        "email": email,
        "expires_in": 600,
        "sent_real_email": sent_real,
        "message": f"6 xonali tasdiqlash kodi {email} manziliga yuborildi."
        if sent_real
        else "Kod yuborildi.",
    }
    return response