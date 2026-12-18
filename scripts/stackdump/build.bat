@echo off
call "C:\Program Files\Microsoft Visual Studio\18\Community\VC\Auxiliary\Build\vcvars64.bat" >nul
cl /nologo /EHsc /O2 stackdump.cpp dbghelp.lib /Fe:stackdump.exe >build.log 2>&1
echo rc=%ERRORLEVEL%
