import hashlib, json, os
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, EmailStr

app = FastAPI()
DB_FILE = "backend/users.json"

class RegisterIn(BaseModel):
    login: str
    email: EmailStr
    password: str

class LoginIn(BaseModel):
    email: EmailStr
    password: str

def load_users() -> list[dict]:
    if not os.path.exists(DB_FILE):
        return []
    with open(DB_FILE, "r", encoding="utf-8") as f:
        return json.load(f)

def save_users(users: list[dict]) -> None:
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(users, f, ensure_ascii=False, indent=2)

def hash_pw(pw: str) -> str:
    return hashlib.sha256(pw.encode()).hexdigest()

@app.post("/api/auth/register")
def register(payload: RegisterIn):
    users = load_users()
    email = payload.email.lower()
    if any(u["email"] == email for u in users):
        raise HTTPException(status_code=400, detail="Bu email allaqachon ro'yxatdan o'tgan")
    user = {
        "login": payload.login.strip(),
        "email": email,
        "password_hash": hash_pw(payload.password),
    }
    users.append(user)
    save_users(users)
    return {"login": user["login"], "email": user["email"]}

@app.post("/api/auth/login")
def login(payload: LoginIn):
    users = load_users()
    email = payload.email.lower()
    pw_hash = hash_pw(payload.password)
    user = next((u for u in users if u["email"] == email and u["password_hash"] == pw_hash), None)
    if not user:
        raise HTTPException(status_code=401, detail="Parol yoki email xato")
    return {"login": user["login"], "email": user["email"]}

# Frontend'ni ham 3000-portda berish uchun (agar hali ulanmagan bo'lsa)
app.mount("/", StaticFiles(directory=".", html=True), name="static")