# Rebuild with fail-closed native verification; never package stale assets after a compiler error.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
Write-Host '[1/3] Building ARM64 static native...'
python -m ziglang cc -target aarch64-linux-musl -Os -static -s -Wall -Wextra -Werror native/sr7410_flash_b.c -o assets/sr7410_flash_b.new
if ($LASTEXITCODE -ne 0) { throw 'Native compiler failed; EXE packaging stopped.' }
Write-Host '[2/3] Checking ELF and supported profiles...'
python -c "import pathlib,struct; p=pathlib.Path('assets/sr7410_flash_b.new'); b=p.read_bytes(); assert b[:5]==b'\x7fELF\x02' and struct.unpack_from('<H',b,18)[0]==183; assert all(x in b for x in [b'6B3',b'7B4',b'8B4']); import cryptography; print('Native ELF64/AArch64 and crypto dependency verified')"
if ($LASTEXITCODE -ne 0) { throw 'Native/dependency verification failed; EXE packaging stopped.' }
Move-Item -LiteralPath 'assets/sr7410_flash_b.new' -Destination 'assets/sr7410_flash_b' -Force
Write-Host '[3/3] Packaging using the version-resource-aware spec...'
python -m PyInstaller --noconfirm --clean SR7410-SSH-Flasher.spec
if ($LASTEXITCODE -ne 0) { throw 'EXE packaging failed.' }
Get-Item -LiteralPath 'dist/SR7410-SSH-Flasher.exe' | Format-Table Name,Length,LastWriteTime
