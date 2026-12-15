@echo off
rem Startar Fritt fall oavsett vilken mapp du står i.
rem Python-miljön ligger på en kort sökväg, eftersom Windows inte kan ladda
rem ljud- och Whisper-biblioteken från alltför långa sökvägar.
cd /d "%~dp0"
"%USERPROFILE%\.fritt-fall\venv\Scripts\python.exe" -X utf8 -m fritt_fall %*
