import ctypes
import hashlib
import os
import tempfile
import urllib.request
from ctypes import wintypes
from pathlib import Path
from urllib.parse import urlparse


INSTALLER_NAME = "ProxyBridge-Setup-4.4.0.exe"
INSTALLER_URL = "https://github.com/InterceptSuite/ProxyBridge/releases/download/v4.4.0_Windows/ProxyBridge-Setup-4.4.0.exe"
INSTALLER_SHA256 = "9215b580de4e98e8d28c88273137aa642cda05a23eab5ff9fa7c3cf500d24a5a"
MAX_INSTALLER_SIZE = 25 * 1024 * 1024
ALLOWED_DOWNLOAD_HOSTS = {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}

SEE_MASK_NOCLOSEPROCESS = 0x00000040
SW_SHOWNORMAL = 1
INFINITE = 0xFFFFFFFF
WAIT_OBJECT_0 = 0
ERROR_CANCELLED = 1223


class _ShellExecuteInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("fMask", wintypes.ULONG),
        ("hwnd", wintypes.HWND),
        ("lpVerb", wintypes.LPCWSTR),
        ("lpFile", wintypes.LPCWSTR),
        ("lpParameters", wintypes.LPCWSTR),
        ("lpDirectory", wintypes.LPCWSTR),
        ("nShow", ctypes.c_int),
        ("hInstApp", wintypes.HINSTANCE),
        ("lpIDList", wintypes.LPVOID),
        ("lpClass", wintypes.LPCWSTR),
        ("hkeyClass", wintypes.HKEY),
        ("dwHotKey", wintypes.DWORD),
        ("hIcon", wintypes.HANDLE),
        ("hProcess", wintypes.HANDLE),
    ]


def download_installer(destination):
    destination = Path(destination)
    temporary = destination.with_name(destination.name + ".download")
    request = urllib.request.Request(INSTALLER_URL, headers={"User-Agent": "Espress0-WARP-Proxy"})
    digest = hashlib.sha256()
    size = 0
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            parsed = urlparse(response.geturl())
            if parsed.scheme != "https" or parsed.hostname not in ALLOWED_DOWNLOAD_HOSTS:
                raise RuntimeError("ProxyBridge installer download redirected to an untrusted host")
            with temporary.open("wb") as output:
                while True:
                    chunk = response.read(64 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > MAX_INSTALLER_SIZE:
                        raise RuntimeError("ProxyBridge installer exceeds the download size limit")
                    digest.update(chunk)
                    output.write(chunk)
        if size < 1024:
            raise RuntimeError("ProxyBridge installer download is incomplete")
        if digest.hexdigest() != INSTALLER_SHA256:
            raise RuntimeError("ProxyBridge installer SHA-256 verification failed")
        with temporary.open("rb") as source:
            if source.read(2) != b"MZ":
                raise RuntimeError("Downloaded file is not a Windows executable")
        os.replace(temporary, destination)
        return destination
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def run_installer(installer):
    if os.name != "nt":
        raise RuntimeError("ProxyBridge installation is only available on Windows")
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(_ShellExecuteInfo)]
    shell32.ShellExecuteExW.restype = wintypes.BOOL
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    info = _ShellExecuteInfo()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = SEE_MASK_NOCLOSEPROCESS
    info.lpVerb = "runas"
    info.lpFile = str(Path(installer).resolve())
    info.nShow = SW_SHOWNORMAL
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        code = ctypes.get_last_error()
        if code == ERROR_CANCELLED:
            raise RuntimeError("Windows administrator approval was cancelled")
        raise ctypes.WinError(code)
    if not info.hProcess:
        raise RuntimeError("Windows did not return the ProxyBridge installer process handle")
    try:
        if kernel32.WaitForSingleObject(info.hProcess, INFINITE) != WAIT_OBJECT_0:
            raise RuntimeError("Could not wait for the ProxyBridge installer")
        exit_code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(exit_code)):
            raise ctypes.WinError(ctypes.get_last_error())
        if exit_code.value != 0:
            raise RuntimeError("ProxyBridge installer exited with code " + str(exit_code.value))
    finally:
        kernel32.CloseHandle(info.hProcess)


def install_proxybridge():
    if os.name != "nt":
        raise RuntimeError("ProxyBridge installation is only available on Windows")
    with tempfile.TemporaryDirectory(prefix="ewp-proxybridge-") as directory:
        installer = download_installer(Path(directory) / INSTALLER_NAME)
        run_installer(installer)
