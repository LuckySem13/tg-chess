@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Chess bot

where python >nul 2>nul
if errorlevel 1 (
  echo Python не найден. Установите Python с https://www.python.org/downloads/ и отметьте "Add Python to PATH".
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo Создаю окружение...
  python -m venv .venv
)
echo Проверяю библиотеки...
".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements.txt

if not exist ".env" (
  echo.
  echo Вставьте токен бота от @BotFather ^(правый клик в окне = вставить^) и нажмите Enter:
  set /p BOT_TOKEN_INPUT=Токен: 
  call :write_env
)

rem Адрес мини-приложения с цветной доской (GitHub Pages)
if not defined WEBAPP_URL set "WEBAPP_URL=https://luckysem13.github.io/tg-chess/"

echo.
echo Бот запущен. Напишите ему /start в Telegram. Чтобы остановить, закройте это окно.
echo.
".venv\Scripts\python.exe" -m bot.main
pause
exit /b 0

:write_env
> ".env" echo BOT_TOKEN=%BOT_TOKEN_INPUT%
>> ".env" echo STOCKFISH_PATH=engine\stockfish.exe
>> ".env" echo WEBHOOK_URL=
exit /b 0
