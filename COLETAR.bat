@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Cotacao programa IG
python coleta_ig.py
echo.
set /p DEPTO=Departamento (ex.: bebidas):
if "%DEPTO%"=="" goto fim
set /p QTD=Quantidade de produtos (Enter = todos):
if "%QTD%"=="" (
  python coleta_ig.py %DEPTO%
) else (
  python coleta_ig.py %DEPTO% --limite %QTD%
)
:fim
echo.
pause
