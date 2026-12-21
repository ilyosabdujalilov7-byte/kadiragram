"""Pydantic schemas for Kadiragram API."""

from __future__ import annotations

import re
from typing import Optional

from pydantic import BaseModel, Field, field_validator

USERNAME_RE = re.compile(r"^[a-zA-Z0-9._]{3,30}$")
ALLOWED_FILTERS = {"normal", "warm", "cool", "vintage", "bw", "vivid", "fade", "dramatic"}


class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=30)
    email: str = Field(min_length=5, max_length=120)
    full_name: str = Field(min_length=2, max_length=60)
    password: str = Field(min_length=6, max_length=128)

    @field_validator("username")
    @classmethod
    def validate_username(cls, value: str) -> str:
        clean = value.strip().lower().lstrip("@")
        if not USERNAME_RE.match(clean):
            raise ValueError(
                "Username 3-30 ta belgidan iborat bo'lib, faqat harf, raqam, nuqta va pastki chiziqdan tashkil topishi kerak."
            )
        return clean

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        clean = value.strip().lower()
        if "@" not in clean or "." not in clean.split("@")[-1]:
            raise ValueError("Email manzil noto'g'ri kiritilgan.")
        return clean

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, value: str) -> str:
        clean = value.strip()
        if len(clean) < 2:
            raise ValueError("Ism kamida 2 ta belgidan iborat bo'lishi kerak.")
        return clean


class LoginRequest(BaseModel):
    identifier: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=1, max_length=128)


class PasswordResetRequest(BaseModel):
    email: str = Field(min_length=5, max_length=120)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        clean = value.strip().lower()
        if "@" not in clean or "." not in clean.split("@")[-1]:
            raise ValueError("Email manzil noto'g'ri kiritilgan.")
        return clean


class PasswordResetConfirmRequest(PasswordResetRequest):
    code: str = Field(min_length=6, max_length=6)
    new_password: str = Field(min_length=6, max_length=128)

    @field_validator("code")
    @classmethod
    def validate_code(cls, value: str) -> str:
        digits = value.strip()
        if not digits.isdigit() or len(digits) != 6:
            raise ValueError("Tasdiqlash kodi 6 ta raqamdan iborat bo'lishi kerak.")
        return digits


class AccountLinkRequest(BaseModel):
    email: str = Field(min_length=5, max_length=120)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        clean = value.strip().lower()
        if "@" not in clean or "." not in clean.split("@")[-1]:
            raise ValueError("Email manzil noto'g'ri kiritilgan.")
        return clean


class OtpRequest(BaseModel):
    email: str = Field(min_length=5, max_length=120)
    password: str = Field(min_length=6, max_length=128)

    @field_validator("email")
    @classmethod
    def validate_google_email(cls, value: str) -> str:
        clean = value.strip().lower()
        if "@" not in clean or "." not in clean.split("@")[-1]:
            raise ValueError("Email manzil noto'g'ri kiritilgan.")
        return clean


class OtpVerifyRequest(BaseModel):
    email: str = Field(min_length=5, max_length=120)
    code: str = Field(min_length=6, max_length=6)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.strip().lower()

    @field_validator("code")
    @classmethod
    def validate_code(cls, value: str) -> str:
        digits = value.strip()
        if not digits.isdigit() or len(digits) != 6:
            raise ValueError("Tasdiqlash kodi 6 ta raqamdan iborat bo'lishi kerak.")
        return digits


class ProfileUpdateRequest(BaseModel):
    username: Optional[str] = None
    full_name: Optional[str] = Field(default=None, min_length=2, max_length=60)
    bio: Optional[str] = Field(default=None, max_length=220)
    website: Optional[str] = Field(default=None, max_length=200)

    @field_validator("username")
    @classmethod
    def validate_username(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        clean = value.strip()
        if not clean:
            raise ValueError("Nik bo'sh bo'lmasligi kerak.")
        return clean


class CommentCreateRequest(BaseModel):
    body: str = Field(min_length=1, max_length=600)

    @field_validator("body")
    @classmethod
    def strip_body(cls, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise ValueError("Izoh bo'sh bo'lishi mumkin emas.")
        return clean


class DirectMessageCreateRequest(BaseModel):
    body: str = Field(min_length=1, max_length=2000)

    @field_validator("body")
    @classmethod
    def strip_body(cls, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise ValueError("Xabar bo'sh bo'lishi mumkin emas.")
        return clean


def normalize_filter(filter_name: Optional[str]) -> str:
    if not filter_name:
        return "normal"
    clean = filter_name.strip().lower()
    return clean if clean in ALLOWED_FILTERS else "normal"
