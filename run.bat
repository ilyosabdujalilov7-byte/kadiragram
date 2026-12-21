@echo off
title Kadiragram Server
echo Kadiragram ishga tushmoqda...
echo Backend manzili: http://localhost:3000
echo Frontendni VS Code'da index.html faylidan Go Live bilan oching.
echo Telefonda shu Wi-Fi tarmog'idagi kompyuterning IPv4 manzilini oching:
echo http://<kompyuter-IPv4-manzili>:3000
python -m uvicorn backend.main:app --reload --host 0.0.0.0 --port 3000
pause
