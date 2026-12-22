@echo off
title Kadiragram Server
echo Kadiragram ishga tushmoqda...
echo Backend manzili: http://localhost:3000
echo Lokal sayt uchun brauzerda http://localhost:3000 ni oching.
echo Telefonda bir xil Wi-Fi tarmog'ida http://KOMPYUTER-IP:3000 ni oching.
echo Server ishlashi uchun bu oynani yopmang.
python -m uvicorn backend.main:app --reload --host 0.0.0.0 --port 3000
pause
