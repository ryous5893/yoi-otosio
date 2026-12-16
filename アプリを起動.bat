@echo off
rem fileflow (file intake app) launcher: double-click to open the app in your browser.
rem Closing this window stops the app.
chcp 65001 >nul
cd /d "%~dp0"
title fileflow
where python >nul 2>nul
if errorlevel 1 (
  echo Python が見つかりません。Python 3.10 以上をインストールしてください。
  pause
  exit /b 1
)
echo ファイル受付・処理アプリを起動しています... このウィンドウを閉じると終了します。
python -m fileflow serve
if errorlevel 1 pause
