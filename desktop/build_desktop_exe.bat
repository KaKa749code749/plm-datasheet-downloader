@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo  打包 华勤PLM规格书下载工具（桌面版·无后台）
echo ============================================

echo [1/3] 检查依赖...
python -m pip install --quiet --upgrade pyinstaller playwright || goto :err

echo [2/3] 开始打包（首次约需 2-5 分钟）...
python -m PyInstaller --noconfirm --clean --onefile --noconsole ^
  --distpath "dist\PLM规格书下载" ^
  --name main ^
  --collect-all playwright ^
  --add-data "static;static" ^
  --hidden-import flask ^
  desktop_gui.py || goto :err

echo [3/3] 打包完成...
if exist "dist\PLM规格书下载\main.exe" (
  echo.
  echo 打包成功: %cd%\dist\PLM规格书下载\main.exe
  echo 双击运行即可，不会启动后台服务、不会监听端口。
) else (
  echo 打包失败：未生成 dist\PLM规格书下载\main.exe
  goto :err
)
pause
exit /b 0

:err
echo.
echo 打包过程出错，请检查上方信息。
pause
exit /b 1
