# Kadiragram

**Kadiragram** — zamonaviy, real-time rasmlar, **Reels**, **Hikoyalar** va ijtimoiy lenta platformasi (**Python FastAPI + WebSocket + SQLite** backend va **HTML / CSS / JS** frontend).

## Imkoniyatlar
- **Google Email + 6 xonali kod (OTP) bilan kirish**: Alohida ro'yxatdan o'tish formasi yo'q — email va parol kiritilganda emailga tasdiqlash kodi yuboriladi. Birinchi marta kirgan email uchun akkaunt avtomatik yaratiladi.
- **Reels**: Vertikal snap-scroll videolar (MP4/WebM/MOV), joylashdan oldin 50–200% video kattalashtirish/kichraytirish, animatsion demo reels, ovoz tugmasi, double-tap like, izohlar va saqlash.
- **Postlar & Hikoyalar**: Rasm yoki video yuklash (video MP4/WebM/MOV/M4V, 45 MB gacha), rasmlar uchun 8 ta filtr, emoji paneli va 24 soatlik hikoyalar.
- **Alohida Qidiruv (Search)**: Akkauntlar, postlar, reels va `#hashtag` bo'yicha tezkor qidiruv.
- **Akkaunt (Profil)**: Postlar / Reels / Saqlanganlar tablari, nik va profilni tahrirlash, avatar yuklash, obunachilar va obunalar.
- **Real-time WebSocket** va **Light / Dark Mode**.
- **Yopiq akkauntlar**: faqat tasdiqlangan obunachilar post va reelslarni ko'radi; obuna so'rovlarini Sozlamalardan boshqarish mumkin.

## Haqiqiy Gmail'ga kod yuborishni yoqish
1. [`.env.example`](.env.example) faylini **`.env`** nomi bilan nusxalang va SMTP qiymatlarini kiriting.
2. Gmail'da 2-Step Verification yoqib, **App Password** yarating: https://myaccount.google.com/apppasswords
3. `.env` fayliga `SMTP_USER` (sizning `@gmail.com`) va `SMTP_PASS` (16 belgili App Password) kiriting.
4. Serverni qayta ishga tushiring.

> `.env` sozlanmagan holatda lokal demo rejim ishlaydi: 6 xonali kod server terminalida va ekrandagi eslatmada ko'rsatiladi.

## Ishga tushirish
- **`run.bat`** faylini ikki marta bosing **yoki** terminalda:
  ```bash
  python -m uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000
  ```
- Kompyuterda oching: **`http://127.0.0.1:8000`**
- Telefonda kompyuter bilan bir xil Wi-Fi tarmog'iga ulanib, kompyuterning IPv4 manzilini oching (masalan, **`http://192.168.1.10:8000`**). IPv4 manzilini Windows'da `ipconfig` buyrug'i orqali toping. Windows Firewall tarmoq orqali ulanishga ruxsat so'rasa, shaxsiy tarmoq uchun ruxsat bering.

> `.env` faqat backend ishlayotgan kompyuter yoki hosting serverida o'qiladi; telefonga ko'chirish shart emas. Agar sayt hostingda ochilayotgan bo'lsa, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER` va `SMTP_PASS` qiymatlarini hostingdagi backend environment sozlamalariga ham kiriting. `SESSION_SECRET` email yuborish uchun ishlatilmaydi.
