@echo off
REM Genera iconos PWA temporales usando PowerShell (sin dependencias externas)
REM Ejecutar desde la carpeta frontend/

echo Creando carpeta icons...
mkdir src\icons 2>nul

echo Generando iconos placeholder con PowerShell...
powershell -Command ^
  "$sizes = @(72,96,128,144,152,192,384,512); ^
   Add-Type -AssemblyName System.Drawing; ^
   foreach ($s in $sizes) { ^
     $bmp = New-Object System.Drawing.Bitmap($s, $s); ^
     $g = [System.Drawing.Graphics]::FromImage($bmp); ^
     $g.Clear([System.Drawing.Color]::FromArgb(255,10,10,15)); ^
     $brush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255,74,127,165)); ^
     $font = New-Object System.Drawing.Font('Arial', ($s/4), [System.Drawing.FontStyle]::Bold); ^
     $g.DrawString('J', $font, $brush, ($s*0.25), ($s*0.25)); ^
     $bmp.Save(\"src\icons\icon-${s}x${s}.png\"); ^
     $g.Dispose(); $bmp.Dispose(); ^
     Write-Host \"Creado: icon-${s}x${s}.png\"; ^
   }"

echo.
echo Iconos generados en frontend/src/icons/
echo Puedes reemplazarlos luego con un logo real.
pause