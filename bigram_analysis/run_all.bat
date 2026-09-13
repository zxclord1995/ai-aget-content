@echo off
REM ============================================================
REM run_all.bat — прогон bigram_analysis.py по всем темам в pages\
REM ============================================================
REM Структура входа:   pages\<тема>\our\*.html + pages\<тема>\competitors\*.html
REM Структура выхода:  out\<тема>\dashboard.html + analysis.xlsx + data.json + dump\
REM
REM Запуск: run_all.bat
REM ============================================================

setlocal enabledelayedexpansion

if not exist pages\ (
    echo ERROR: папка pages\ не найдена
    echo Создай структуру: pages\^<тема^>\our\^<html^> + pages\^<тема^>\competitors\^<html^>
    exit /b 1
)

set TOPICS_COUNT=0
for /d %%T in (pages\*) do (
    set /a TOPICS_COUNT+=1
    echo.
    echo ============================================================
    echo Тема: %%~nxT
    echo ============================================================
    py bigram_analysis.py ^
        --input "%%T" ^
        --output-dir "out\%%~nxT" ^
        --topic-name "%%~nxT" ^
        --dump-text
    if errorlevel 1 (
        echo WARNING: %%~nxT упала, продолжаю...
    )
)

echo.
echo ============================================================
echo Обработано тем: %TOPICS_COUNT%
echo Результаты:     out\
echo ============================================================
