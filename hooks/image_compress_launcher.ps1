# Usage: image_compress_launcher.ps1 PYTHON SCRIPT
# If the hook cannot run, text messages still go through and images are held.
param([string]$Python, [string]$Script)

$stream = New-Object IO.MemoryStream
[Console]::OpenStandardInput().CopyTo($stream)
$bytes = $stream.ToArray()

try {
    $process = New-Object Diagnostics.Process
    $process.StartInfo.FileName = $Python
    $process.StartInfo.Arguments = '"' + $Script + '"'
    $process.StartInfo.UseShellExecute = $false
    $process.StartInfo.RedirectStandardInput = $true
    [void]$process.Start()
    $process.StandardInput.BaseStream.Write($bytes, 0, $bytes.Length)
    $process.StandardInput.Close()
    $process.WaitForExit()
    if ($process.ExitCode -eq 0) { exit 0 }
} catch {}

$text = [Text.Encoding]::UTF8.GetString($bytes)
if ($text -match '"type"\s*:\s*"image"|\.hei[cf]"') {
    [Console]::Error.WriteLine("Image check could not run, so nothing was sent. Re-run install.py, or remove it with: python install.py --uninstall")
    exit 2
}
exit 0
