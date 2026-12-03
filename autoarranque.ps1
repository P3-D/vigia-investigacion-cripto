# Inicio automático de Vigía de Tendencia al iniciar sesión en Windows (sin permisos de administrador).
# Arranca con un icono en la bandeja del sistema (iconos ocultos): clic = abrir el panel; clic derecho = menú.
#   .\autoarranque.ps1 instalar   → crea el acceso en la carpeta Inicio y arranca Vigía ahora
#   .\autoarranque.ps1 quitar     → borra el acceso (Vigía deja de arrancar solo)
#   .\autoarranque.ps1 detener    → detiene el Vigía que esté corriendo en segundo plano
#   .\autoarranque.ps1 estado     → dice si está instalado y si está corriendo
param([ValidateSet("instalar", "quitar", "detener", "estado")][string]$accion = "estado")

$raiz = $PSScriptRoot
$pythonw = Join-Path $raiz ".venv\Scripts\pythonw.exe"
$acceso = Join-Path ([Environment]::GetFolderPath("Startup")) "Vigia de Tendencia.lnk"

function Get-VigiaProceso {
    Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe' OR Name = 'python.exe'" |
        Where-Object { $_.CommandLine -like "*-m app*" -and ($_.CommandLine -like "*$raiz*" -or $_.ExecutablePath -like "$raiz*") }
}

switch ($accion) {
    "instalar" {
        $sh = New-Object -ComObject WScript.Shell
        $l = $sh.CreateShortcut($acceso)
        $l.TargetPath = $pythonw
        $l.Arguments = "-m app.bandeja"
        $l.WorkingDirectory = $raiz
        $l.Description = "Vigía de Tendencia (modo papel) en http://127.0.0.1:8000, con icono en la bandeja"
        $l.WindowStyle = 7
        $l.Save()
        Write-Output "Inicio automático instalado: $acceso"
        $previo = Get-VigiaProceso
        if ($previo) {  # sustituye una copia antigua sin icono por la de la bandeja
            $previo | ForEach-Object { taskkill /PID $_.ProcessId /T /F | Out-Null }
            Start-Sleep -Seconds 2
        }
        Start-Process -FilePath $pythonw -ArgumentList "-m", "app.bandeja" -WorkingDirectory $raiz -WindowStyle Hidden
        Write-Output "Vigía arrancado con icono en la bandeja → http://127.0.0.1:8000 (registro en data\vigia.log)"
    }
    "quitar" {
        if (Test-Path $acceso) { Remove-Item $acceso; Write-Output "Inicio automático quitado." }
        else { Write-Output "No estaba instalado." }
    }
    "detener" {
        $p = Get-VigiaProceso
        if ($p) { $p | ForEach-Object { taskkill /PID $_.ProcessId /T /F | Out-Null }; Write-Output "Vigía detenido." }
        else { Write-Output "Vigía no estaba corriendo." }
    }
    "estado" {
        Write-Output ("Inicio automático: " + $(if (Test-Path $acceso) { "instalado" } else { "no instalado" }))
        $p = Get-VigiaProceso
        Write-Output ("Corriendo: " + $(if ($p) { "sí (PID " + (($p | ForEach-Object ProcessId) -join ", ") + ")" } else { "no" }))
    }
}
