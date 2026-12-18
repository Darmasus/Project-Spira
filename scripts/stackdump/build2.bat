@echo off
call "C:\Program Files\Microsoft Visual Studio\18\Community\VC\Auxiliary\Build\vcvars64.bat" >nul 2>nul
cl /nologo /EHsc /O2 eeramdump.cpp /Fe:eeramdump.exe >build2.log 2>&1
echo rc=%ERRORLEVEL%
