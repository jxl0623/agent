@echo off
cd /d %~dp0
powershell -Command "Start-Process cmd -Verb RunAs -ArgumentList '/k cd /d D:\agent\napcat_manual\napcat && launcher.bat'"
