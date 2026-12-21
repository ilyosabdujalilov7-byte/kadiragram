# Kadiragram

**Kadiragram** — zamonaviy, real-time rasmlar, **Reels**, **Hikoyalar** va ijtimoiy lenta platformasi (**Python FastAPI + WebSocket + SQLite** backend va **HTML / CSS / JS** frontend).

## Imkoniyatlar
- **Email va parol bilan kirish**: Oldindan mavjud akkaunt email hamda parol bilan kiradi. Tasdiqlash kodi yuborilmaydi; noto'g'ri email yoki parolda kirish rad etiladi.
- **Ulangan akkauntlar**: Sozlamalarda ikkinchi akkauntni email va parol bilan bir marta ulang, keyin akkauntlar orasida parolsiz o'ting. Parol saqlanmaydi va ulanish serverda saqlanib, boshqa qurilmalarda ham ishlaydi.
- **Reels**: Vertikal snap-scroll videolar (MP4/WebM/MOV), joylashdan oldin 50–200% video kattalashtirish/kichraytirish, animatsion demo reels, ovoz tugmasi, double-tap like, izohlar va saqlash.
- **Postlar & Hikoyalar**: Rasm yoki video yuklash (video MP4/WebM/MOV/M4V, 45 MB gacha), rasmlar uchun 8 ta filtr, emoji paneli va 24 soatlik hikoyalar.
- **Alohida Qidiruv (Search)**: Akkauntlar, postlar, reels va `#hashtag` bo'yicha tezkor qidiruv.
- **Akkaunt (Profil)**: Postlar / Reels / Saqlanganlar tablari, nik va profilni tahrirlash, avatar yuklash, obunachilar va obunalar.
- **Real-time bildirishnomalar**: obuna, layk va post/reels izohlari; xabarlarda o'qilmagan yozganlar soni ko'rsatiladi.
- **Real-time WebSocket** va **Light / Dark Mode**.
- **Yopiq akkauntlar**: faqat tasdiqlangan obunachilar post va reelslarni ko'radi; obuna so'rovlarini Sozlamalardan boshqarish mumkin.

## Kirish haqida
Email va Kadiragram akkaunti yaratilganda belgilangan parol bilan kiring. Gmail paroli yoki `.env` dagi `SMTP_PASS` login uchun ishlatilmaydi; `SMTP_PASS` faqat serverdan email yuboradi. Parol email orqali yuborilmaydi.

Parol esdan chiqqan bo'lsa, kirish oynasidagi **Parolni unutdingizmi?** orqali email kodi bilan yangilash mumkin. Kod oddiy kirishda so'ralmaydi.

Ulangan akkaunt qo'shishda ikkinchi akkaunt paroli faqat tekshiruv uchun ishlatiladi va bazaga yozilmaydi. Keyingi o'tishlar faqat oldindan ulangan akkauntlar uchun ruxsat etiladi.

## Ishga tushirish
- **`run.bat`** faylini ikki marta bosing **yoki** terminalda:
  ```bash
  python -m uvicorn backend.main:app --reload --host 0.0.0.0 --port 3000
  ```
- Render'dagi akkauntingiz bilan ishlash uchun VS Code'da [`frontend/index.html`](frontend/index.html) faylidan **Open with Live Server** ni tanlang. Live Server frontend so'rovlarini `https://kadiragram.onrender.com` backendiga yuboradi.
- Lokal backend va alohida lokal baza bilan ishlash uchun yuqoridagi buyruqni ishga tushirib **`http://localhost:3000`** manzilini oching. Lokal va Render bazalari alohida.
- Telefonda kompyuter bilan bir xil Wi-Fi tarmog'iga ulanib, kompyuterning IPv4 manzilini oching (masalan, **`http://192.168.1.10:3000`**). IPv4 manzilini Windows'da `ipconfig` buyrug'i orqali toping. Windows Firewall tarmoq orqali ulanishga ruxsat so'rasa, shaxsiy tarmoq uchun ruxsat bering.

## Render'da ishga tushirish
- Render'da **New + → Blueprint** tanlab, repository'dagi `render.yaml` faylidan servis yarating. Deploy tugagach, Render bergan HTTPS manzilini oching.

> `.env` faqat backend ishlayotgan kompyuter yoki hosting serverida o'qiladi; telefonga ko'chirish shart emas. Agar sayt hostingda ochilayotgan bo'lsa, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER` va `SMTP_PASS` qiymatlarini hostingdagi backend environment sozlamalariga ham kiriting.

