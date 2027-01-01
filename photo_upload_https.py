"""Windows 本机照片上传 HTTPS 的自动证书准备."""

from __future__ import annotations

import base64
import ctypes
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


MARKER_NAME = 'photo-upload-auto.json'
_CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
_GENERATE_CERTIFICATE = r'''
$ErrorActionPreference = 'Stop'
$certPath = [Environment]::GetEnvironmentVariable('HOSHIMI_PHOTO_CERT_TEMP')
$keyPath = [Environment]::GetEnvironmentVariable('HOSHIMI_PHOTO_KEY_TEMP')
$key = [Security.Cryptography.RSA]::Create(2048)
$certificate = $null
try {
    $request = [Security.Cryptography.X509Certificates.CertificateRequest]::new(
        'CN=Hoshimi Local Photo', $key,
        [Security.Cryptography.HashAlgorithmName]::SHA256,
        [Security.Cryptography.RSASignaturePadding]::Pkcs1)
    $san = [Security.Cryptography.X509Certificates.SubjectAlternativeNameBuilder]::new()
    $san.AddIpAddress([Net.IPAddress]::Loopback)
    $san.AddIpAddress([Net.IPAddress]::IPv6Loopback)
    $san.AddDnsName('localhost')
    $request.CertificateExtensions.Add($san.Build())
    $request.CertificateExtensions.Add(
        [Security.Cryptography.X509Certificates.X509BasicConstraintsExtension]::new(
            $true, $true, 0, $true))
    $keyUsage = (
        [Security.Cryptography.X509Certificates.X509KeyUsageFlags]::DigitalSignature -bor
        [Security.Cryptography.X509Certificates.X509KeyUsageFlags]::KeyEncipherment -bor
        [Security.Cryptography.X509Certificates.X509KeyUsageFlags]::KeyCertSign)
    $request.CertificateExtensions.Add(
        [Security.Cryptography.X509Certificates.X509KeyUsageExtension]::new(
            $keyUsage, $true))
    $usage = [Security.Cryptography.OidCollection]::new()
    [void]$usage.Add([Security.Cryptography.Oid]::new('1.3.6.1.5.5.7.3.1'))
    $request.CertificateExtensions.Add(
        [Security.Cryptography.X509Certificates.X509EnhancedKeyUsageExtension]::new(
            $usage, $true))
    $certificate = $request.CreateSelfSigned(
        [DateTimeOffset]::UtcNow.AddMinutes(-5),
        [DateTimeOffset]::UtcNow.AddDays(365))
    [IO.File]::WriteAllText(
        $certPath, $certificate.ExportCertificatePem(),
        [Text.UTF8Encoding]::new($false))
    [IO.File]::WriteAllText(
        $keyPath, $key.ExportPkcs8PrivateKeyPem(),
        [Text.UTF8Encoding]::new($false))
} finally {
    if ($null -ne $certificate) { $certificate.Dispose() }
    $key.Dispose()
}
'''


def _run_powershell(script: str, environment: dict[str, str]) -> None:
    """用 PowerShell 7 执行本机证书生成, 不经过 shell 拼接用户路径."""
    executable = shutil.which('pwsh')
    if not executable:
        raise RuntimeError('自动启用照片上传需要 PowerShell 7, 未找到 pwsh')
    encoded = base64.b64encode(script.encode('utf-16le')).decode('ascii')
    try:
        completed = subprocess.run(
            [executable, '-NoLogo', '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded],
            capture_output=True,
            text=True,
            encoding='utf-8',
            env=environment,
            creationflags=_CREATE_NO_WINDOW,
            timeout=30,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError('生成本机照片上传证书超时') from error
    if completed.returncode:
        detail = completed.stderr.strip() or completed.stdout.strip() or '未知错误'
        raise RuntimeError(f'生成本机照片上传证书失败: {detail}')


def _write_certificate(cert_file: Path, key_file: Path) -> None:
    """在服务端目录写入由 PowerShell 生成的临时证书与私钥."""
    cert_file.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.photo-https-', dir=cert_file.parent) as temporary:
        temporary_dir = Path(temporary)
        temporary_cert = temporary_dir / 'cert.pem'
        temporary_key = temporary_dir / 'key.pem'
        environment = os.environ.copy()
        environment['HOSHIMI_PHOTO_CERT_TEMP'] = str(temporary_cert)
        environment['HOSHIMI_PHOTO_KEY_TEMP'] = str(temporary_key)
        _run_powershell(_GENERATE_CERTIFICATE, environment)
        os.replace(temporary_cert, cert_file)
        os.replace(temporary_key, key_file)


def _certificate_thumbprint(cert_file: Path) -> str:
    """按 Windows 证书库约定从第一张 PEM 证书计算 SHA-1 指纹."""
    raw = cert_file.read_text(encoding='ascii')
    body = []
    inside = False
    for line in raw.splitlines():
        if line == '-----BEGIN CERTIFICATE-----':
            inside = True
            continue
        if line == '-----END CERTIFICATE-----':
            break
        if inside:
            body.append(line.strip())
    if not body:
        raise RuntimeError('照片上传证书不是有效 PEM')
    return hashlib.sha1(base64.b64decode(''.join(body), validate=True)).hexdigest().upper()


def _certificate_is_trusted(cert_file: Path) -> bool:
    """检查当前用户和本机根证书注册表是否已有该精确指纹."""
    try:
        import winreg
    except ImportError:
        return False
    thumbprint = _certificate_thumbprint(cert_file)
    path = fr'Software\Microsoft\SystemCertificates\Root\Certificates\{thumbprint}'
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, path):
                return True
        except OSError:
            continue
    return False


def _trust_prompt_available() -> bool:
    """只在有交互控制台的桌面进程中打开 Windows 证书确认窗口."""
    if os.name != 'nt':
        return False
    try:
        return bool(ctypes.windll.kernel32.GetConsoleWindow())
    except (AttributeError, OSError):
        return False


def _trust_hint(cert_file: Path) -> str:
    """返回无交互环境可手动执行的一键信任命令."""
    return f'certutil -user -f -addstore Root "{cert_file}"'


def _request_certificate_trust(cert_file: Path) -> None:
    """异步打开系统根证书确认窗口, 不阻塞服务启动."""
    if _trust_prompt_available():
        certutil = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'certutil.exe'
        try:
            subprocess.Popen(
                [str(certutil), '-user', '-f', '-addstore', 'Root', str(cert_file)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=_CREATE_NO_WINDOW,
            )
        except OSError as error:
            print(f'[服务端] 打开照片上传证书确认窗口失败: {error}')
        else:
            print('[服务端] 照片上传证书尚未受信任, 已打开 Windows 安全警告, 请确认安装后重新进入游戏.')
    print(f'[服务端] 如果未看到证书确认窗口, 请手动执行: {_trust_hint(cert_file)}')


def ensure_photo_upload_https(
        cert_file: Path, key_file: Path, *, enable_https: bool,
        auto_enable: bool = False) -> bool:
    """让旧 Windows 安装在启动时具备可用的回环 HTTPS 证书."""
    if os.name != 'nt' or (not enable_https and not auto_enable):
        return enable_https
    cert_file = Path(cert_file)
    key_file = Path(key_file)
    cert_exists = cert_file.is_file()
    key_exists = key_file.is_file()
    marker = cert_file.parent / MARKER_NAME
    marker_exists = marker.is_file()
    if not enable_https and not marker_exists and (cert_exists or key_exists):
        return False
    if cert_exists != key_exists:
        raise RuntimeError('HTTPS 证书文件不完整, cert.pem 与 key.pem 必须同时存在')
    generated = not cert_exists
    if not cert_exists:
        _write_certificate(cert_file, key_file)
    if generated and not marker_exists:
        marker.write_text('{\n  "version": 1\n}\n', encoding='utf-8')
    if not _certificate_is_trusted(cert_file):
        _request_certificate_trust(cert_file)
    return True
