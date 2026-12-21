@echo off
title Kadiragram Server
echo Kadiragram ishga tushmoqda...
echo Kompyuterda oching: http://127.0.0.1:8000
echo Telefonda shu Wi-Fi tarmog'idagi kompyuterning IPv4 manzilini oching:
echo http://<kompyuter-IPv4-manzili>:8000
python -m uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000
pause
