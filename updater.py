"""Download only signed ShuffleRelay releases and replace the portable executable on exit."""

import base64
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


VERSION = "1.1.0"
RELEASES = "https://github.com/Deng919/ShuffleRelay/releases"
PUBLIC_KEY = bytes.fromhex("d2fe1f85d6d24839bd99340984a1a44754857b5e832c9062fd109fe5201d13ed")
MAX_BYTES = 512 * 1024 * 1024
RELEASE_HOSTS = {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}


class ReleaseRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != "https" or target.netloc not in RELEASE_HOSTS:
            raise ValueError("更新地址不受信任。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_release(url):
    request = Request(url, headers={"User-Agent": f"ShuffleRelay/{VERSION}"})
    return build_opener(ReleaseRedirect()).open(request, timeout=20)


def version_tuple(version: str) -> tuple[int, ...]:
    if not re.fullmatch(r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}", version):
        raise ValueError("更新版本号格式无效。")
    return tuple(map(int, version.split(".")))


@dataclass(frozen=True)
class Release:
    version: str
    size: int
    sha256: str

    def signed_bytes(self) -> bytes:
        return f"ShuffleRelay Windows x64\n{self.version}\n{self.size}\n{self.sha256}\n".encode("ascii")

    @classmethod
    def verify(cls, manifest: dict):
        release = cls(manifest["version"], manifest["size"], manifest["sha256"])
        version_tuple(release.version)
        if type(release.size) is not int or not 0 < release.size <= MAX_BYTES:
            raise ValueError("更新文件大小无效。")
        if not re.fullmatch("[0-9a-f]{64}", release.sha256):
            raise ValueError("更新文件摘要无效。")
        signature = base64.b64decode(manifest["signature"], validate=True)
        Ed25519PublicKey.from_public_bytes(PUBLIC_KEY).verify(signature, release.signed_bytes())
        return release


def check_update() -> Release | None:
    with open_release(f"{RELEASES}/latest/download/update.json") as response:
        manifest = response.read(8193)
    if len(manifest) > 8192:
        raise ValueError("更新清单过大。")
    release = Release.verify(json.loads(manifest))
    return release if version_tuple(release.version) > version_tuple(VERSION) else None


def digest_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@dataclass(frozen=True)
class StagedUpdate:
    target: Path
    candidate: Path
    original_digest: str
    new_digest: str


def download_update(release: Release, report) -> StagedUpdate:
    target = Path(sys.executable).resolve()
    original_digest = digest_file(target)
    candidate = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=target.parent, prefix=".ShuffleRelay-update-", suffix=".exe", delete=False,
        ) as stream:
            candidate = Path(stream.name)
            digest = hashlib.sha256()
            size = 0
            reported = -1
            with open_release(f"{RELEASES}/download/v{release.version}/ShuffleRelay.exe") as response:
                while chunk := response.read(1024 * 1024):
                    size += len(chunk)
                    if size > release.size:
                        raise ValueError("下载文件超过签名清单中的大小。")
                    stream.write(chunk)
                    digest.update(chunk)
                    progress = size * 100 // release.size
                    if progress // 5 != reported:
                        reported = progress // 5
                        report(f"正在下载 ShuffleRelay {release.version} · {progress}%")
        if size != release.size or digest.hexdigest() != release.sha256:
            raise ValueError("下载文件未通过完整性校验。")
        return StagedUpdate(target, candidate, original_digest, release.sha256)
    except Exception:
        if candidate:
            candidate.unlink(missing_ok=True)
        raise


# The helper uses environment variables for paths and never interprets download content as script.
INSTALL_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$target = $env:SHUFFLERELAY_UPDATE_TARGET
$stage = $env:SHUFFLERELAY_UPDATE_STAGE
$backup = $stage + '.bak'
$replaced = $false
function Read-Sha256([string]$path) {
    $algorithm = [Security.Cryptography.SHA256]::Create()
    try {
        $stream = [IO.File]::OpenRead($path)
        try { return [BitConverter]::ToString($algorithm.ComputeHash($stream)).Replace('-', '') }
        finally { $stream.Dispose() }
    } finally { $algorithm.Dispose() }
}
try {
    $parent = Get-Process -Id ([int]$env:SHUFFLERELAY_UPDATE_PID) -ErrorAction SilentlyContinue
    if ($parent -and -not $parent.WaitForExit(30000)) { throw 'ShuffleRelay did not exit.' }
    if ((Read-Sha256 $stage) -ne $env:SHUFFLERELAY_UPDATE_HASH) {
        throw 'The downloaded file failed validation.'
    }
    for ($attempt = 0; $attempt -lt 40; $attempt++) {
        try {
            if ((Read-Sha256 $target) -ne $env:SHUFFLERELAY_UPDATE_OLD_HASH) {
                throw 'The application changed while the update was downloading.'
            }
            [IO.File]::Replace($stage, $target, $backup)
            $replaced = $true
            break
        } catch [IO.IOException] {
            if ($attempt -eq 39) { throw }
            Start-Sleep -Milliseconds 250
        }
    }
    $start = New-Object Diagnostics.ProcessStartInfo
    $start.FileName = $target
    $start.Arguments = $env:SHUFFLERELAY_UPDATE_ARGS
    $start.WorkingDirectory = [IO.Path]::GetDirectoryName($target)
    $start.UseShellExecute = $false
    $start.EnvironmentVariables['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
    $child = [Diagnostics.Process]::Start($start)
    if ($child.WaitForExit(4500) -and $child.ExitCode -ne 0) { throw 'The updated app could not start.' }
    Remove-Item -LiteralPath $backup -Force -ErrorAction SilentlyContinue
} catch {
    $problem = $_.Exception.Message
    if ($replaced) {
        try { [IO.File]::Replace($backup, $target, $null) }
        catch { $problem += " Restore the previous EXE from: $backup" }
    }
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Force -ErrorAction SilentlyContinue }
    Add-Type -AssemblyName System.Windows.Forms
    [void][Windows.Forms.MessageBox]::Show($problem, 'ShuffleRelay update')
}
"""


def restart_with_update(update: StagedUpdate, arguments: list[str]) -> None:
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    environment = {
        **os.environ,
        "SHUFFLERELAY_UPDATE_TARGET": str(update.target),
        "SHUFFLERELAY_UPDATE_STAGE": str(update.candidate),
        "SHUFFLERELAY_UPDATE_PID": str(os.getpid()),
        "SHUFFLERELAY_UPDATE_HASH": update.new_digest,
        "SHUFFLERELAY_UPDATE_OLD_HASH": update.original_digest,
        "SHUFFLERELAY_UPDATE_ARGS": subprocess.list2cmdline(arguments),
    }
    command = base64.b64encode(INSTALL_SCRIPT.encode("utf-16-le")).decode("ascii")
    subprocess.Popen(
        [str(powershell), "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-EncodedCommand", command],
        cwd=update.target.parent, env=environment, creationflags=subprocess.CREATE_NO_WINDOW,
    )
