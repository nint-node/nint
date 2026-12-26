$ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'
winget install --id 9PLGFDGQWCTS --source msstore --accept-package-agreements --accept-source-agreements --disable-interactivity | Select-Object -Last 2
$p = Get-AppxPackage -Name NINT.NINT
$sdk = Get-ChildItem 'C:\Program Files (x86)\Windows Kits\10\bin\10.*\x64\makeappx.exe' | Sort-Object FullName | Select-Object -Last 1
$dir = $sdk.DirectoryName
$c = New-SelfSignedCertificate -Type Custom -Subject 'CN=NINTPrueba' -KeyUsage DigitalSignature -CertStoreLocation Cert:\CurrentUser\My -TextExtension @('2.5.29.37={text}1.3.6.1.5.5.7.3.3','2.5.29.19={text}')
Export-Certificate -Cert $c -FilePath C:\p.cer | Out-Null
Import-Certificate -FilePath C:\p.cer -CertStoreLocation Cert:\LocalMachine\TrustedPeople | Out-Null
Copy-Item $p.InstallLocation C:\w -Recurse
Get-AppxPackage -Name NINT.NINT | Remove-AppxPackage            # el de verdad fuera: nunca se ha abierto
Remove-Item C:\w\AppxSignature.p7x, C:\w\AppxBlockMap.xml, 'C:\w\`[Content_Types`].xml', C:\w\AppxMetadata, C:\w\motor, C:\w\trozo -Recurse -Force -ErrorAction SilentlyContinue
Copy-Item nodo\app-store\nint_store.py C:\w\app\nint_store.py -Force
python -m pip install -q --no-deps --target C:\w\python\Lib\site-packages typing_extensions==4.16.0
'https://127.0.0.1:9' | Set-Content C:\w\app\url -NoNewline -Encoding ascii          # sin red: no se da de alta nada
foreach ($v in '9.0.1.0','9.0.2.0') {
  $m = Get-Content nodo\app-store\AppxManifest.xml -Raw -Encoding utf8
  $m = $m.Replace('__VERSION__',$v).Replace('CN=8DC37982-5256-423F-B446-DD2F7F8F0CE5','CN=NINTPrueba').Replace('Name="NINT.NINT"','Name="NINT.Prueba"')
  [IO.File]::WriteAllText('C:\w\AppxManifest.xml',$m)
  $v | Set-Content C:\w\app\version -NoNewline -Encoding ascii
  & "$dir\makeappx.exe" pack /o /d C:\w /p "C:\$v.msix" | Select-Object -Last 1
  & "$dir\signtool.exe" sign /fd SHA256 /sha1 $c.Thumbprint "C:\$v.msix" | Select-Object -Last 2
}
function Fondo { try { $t = New-Object Net.Sockets.TcpClient('127.0.0.1',11437); $b = New-Object byte[] 64; $n = $t.GetStream().Read($b,0,64); $t.Close(); [Text.Encoding]::ASCII.GetString($b,0,$n).Trim() } catch { 'nadie' } }
Add-AppxPackage C:\9.0.1.0.msix
$q = Get-AppxPackage -Name NINT.Prueba
Start-Process explorer.exe 'nint:fondo'
foreach ($i in 1..30) { Start-Sleep 2; if ((Fondo) -ne 'nadie') { break } }
"antes: $(Fondo)"
if ((Fondo) -eq 'nadie') { exit 1 }
'import nint_store as S; S.reabrir_por_si_acaso(minutos=2); S.log("prueba: tarea pedida")' | Set-Content C:\Users\Public\r.py -Encoding ascii
Invoke-CommandInDesktopPackage -PackageFamilyName $q.PackageFamilyName -AppId NINT -Command (Join-Path $q.InstallLocation 'python\python.exe') -Args 'C:\Users\Public\r.py'
Start-Sleep 15
Get-ScheduledTask -TaskName 'NINT reabrir' | Get-ScheduledTaskInfo | Format-List TaskName,NextRunTime,LastTaskResult
(Get-ScheduledTask -TaskName 'NINT reabrir').Settings | Format-List DisallowStartIfOnBatteries,StartWhenAvailable
"$(Get-Date -Format T) instalando la 9.0.2.0"
Add-AppxPackage C:\9.0.2.0.msix -ForceApplicationShutdown
$ok = $false
foreach ($i in 1..24) { $f = Fondo; "$(Get-Date -Format T) $f"; if ($f -like '*9.0.2.0*') { $ok = $true; break }; Start-Sleep 8 }
Get-ScheduledTaskInfo -TaskName 'NINT reabrir' | Format-List LastRunTime,LastTaskResult
Get-CimInstance Win32_Process -Filter "Name like 'python%'" | Format-List Name,CommandLine
Get-ChildItem "$env:LOCALAPPDATA\Packages\NINT.Prueba*" -Recurse -Filter *.log -ErrorAction SilentlyContinue | Select-Object -First 3 | ForEach-Object { $_.FullName; Get-Content $_.FullName -Tail 25 -Encoding utf8 }
if (-not $ok) { exit 1 }
