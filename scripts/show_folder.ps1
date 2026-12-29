param([Parameter(Mandatory)][string]$Folder)
# Opens $Folder in File Explorer, minimized without focus, with a normal size for when it is restored: 0.325 of the
# screen's working width by 0.417 of its height, centred.
$ErrorActionPreference = 'Stop'
if (-not (Test-Path -LiteralPath $Folder -PathType Container)) { throw "No folder at $Folder. Give the path of an existing folder." }
# The long form, as Explorer reports it: a short 8.3 path would never match. -Force: also a hidden folder.
$path = (Get-Item -LiteralPath $Folder -Force).FullName.TrimEnd([char]92)
Add-Type -AssemblyName System.Windows.Forms
Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class Win {
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }
    [StructLayout(LayoutKind.Sequential)] public struct PLACEMENT {
        public int length, flags, showCmd; public POINT min, max; public RECT normal;
    }
    [DllImport("user32.dll")] public static extern bool GetWindowPlacement(IntPtr h, ref PLACEMENT p);
    [DllImport("user32.dll")] public static extern bool SetWindowPlacement(IntPtr h, ref PLACEMENT p);
}
'@
$shell = New-Object -ComObject Shell.Application
function Find-Window {
    foreach ($w in $shell.Windows()) {
        try { if ($w.Document.Folder.Self.Path.TrimEnd([char]92) -eq $path) { return $w } } catch {}  # no folder in it, or just closed
    }
}
$window = Find-Window
if (-not $window) {
    # 7 = minimized without taking the focus; Start-Process cannot do that
    (New-Object -ComObject WScript.Shell).Run('explorer.exe "' + $path + '"', 7, $false) | Out-Null
    for ($i = 0; $i -lt 50 -and -not $window; $i++) { Start-Sleep -Milliseconds 100; $window = Find-Window }
}
if (-not $window) { throw "No Explorer window for $path appeared within 5 s. Open the folder by hand." }
Start-Sleep -Milliseconds 500  # Explorer places its window after it lists the folder
$handle = [IntPtr]$window.HWND
$area = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
$p = New-Object Win+PLACEMENT
$p.length = [Runtime.InteropServices.Marshal]::SizeOf($p)
[Win]::GetWindowPlacement($handle, [ref]$p) | Out-Null
$width = [int]($area.Width * 0.325); $height = [int]($area.Height * 0.417)
$rect = New-Object Win+RECT
$rect.Left = [int](($area.Width - $width) / 2)  # counted from the working area, not the screen
$rect.Top = [int](($area.Height - $height) / 2)
$rect.Right = $rect.Left + $width; $rect.Bottom = $rect.Top + $height
$p.normal = $rect
$p.flags = 0  # else a window that was maximized before it was minimized restores maximized
if ($p.showCmd -eq 2) { $p.showCmd = 7 } else { $p.showCmd = 4 }  # stay minimized, or stay shown, without focus
if (-not [Win]::SetWindowPlacement($handle, [ref]$p)) { throw "Could not set the window size for $path. Set the size by hand." }
Start-Sleep -Milliseconds 500
[Win]::GetWindowPlacement($handle, [ref]$p) | Out-Null
"{0}x{1} at {2},{3}, state {4} (screen {5}x{6})" -f ($p.normal.Right - $p.normal.Left), ($p.normal.Bottom - $p.normal.Top), $p.normal.Left, $p.normal.Top, $p.showCmd, $area.Width, $area.Height
