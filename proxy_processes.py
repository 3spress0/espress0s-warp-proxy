import ctypes
import os
import socket
import struct
import subprocess


_ACTIVE_STATES = {3, 4, 5, 6, 7, 8, 9, 10}
_ERROR_INSUFFICIENT_BUFFER = 122
_TCP_TABLE_OWNER_PID_ALL = 5
_AF_INET = 2


def matching_client_pids(rows, port, own_pid=None):
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("port must be 1–65535")
    own_pid = os.getpid() if own_pid is None else own_pid
    return sorted({pid for state, remote_address, remote_port, pid in rows
                   if state in _ACTIVE_STATES and remote_address == "127.0.0.1"
                   and remote_port == port and pid not in (0, own_pid)})


def get_proxy_client_pids(port, own_pid=None):
    if os.name != "nt":
        raise OSError("Proxy application discovery requires Windows")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("port must be 1–65535")

    class TCPROW_OWNER_PID(ctypes.Structure):
        _fields_ = [("dwState", ctypes.c_uint32), ("dwLocalAddr", ctypes.c_uint32),
                    ("dwLocalPort", ctypes.c_uint32), ("dwRemoteAddr", ctypes.c_uint32),
                    ("dwRemotePort", ctypes.c_uint32), ("dwOwningPid", ctypes.c_uint32)]

    iphlpapi = ctypes.WinDLL("iphlpapi.dll", use_last_error=True)
    get_table = iphlpapi.GetExtendedTcpTable
    get_table.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32), ctypes.c_int,
                          ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    get_table.restype = ctypes.c_uint32

    size = ctypes.c_uint32(0)
    result = get_table(None, ctypes.byref(size), 0, _AF_INET, _TCP_TABLE_OWNER_PID_ALL, 0)
    if result not in (0, _ERROR_INSUFFICIENT_BUFFER):
        raise OSError(result, "GetExtendedTcpTable failed")
    if not size.value:
        return []

    buffer = ctypes.create_string_buffer(size.value)
    result = get_table(buffer, ctypes.byref(size), 0, _AF_INET, _TCP_TABLE_OWNER_PID_ALL, 0)
    if result == _ERROR_INSUFFICIENT_BUFFER:
        buffer = ctypes.create_string_buffer(size.value)
        result = get_table(buffer, ctypes.byref(size), 0, _AF_INET, _TCP_TABLE_OWNER_PID_ALL, 0)
    if result:
        raise OSError(result, "GetExtendedTcpTable failed")

    count = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_uint32)).contents.value
    rows = (TCPROW_OWNER_PID * count).from_buffer(buffer, ctypes.sizeof(ctypes.c_uint32))
    parsed = []
    for row in rows:
        remote_address = socket.inet_ntoa(struct.pack("=I", row.dwRemoteAddr))
        remote_port = socket.ntohs(row.dwRemotePort & 0xFFFF)
        parsed.append((row.dwState, remote_address, remote_port, row.dwOwningPid))
    return matching_client_pids(parsed, port, own_pid)


def close_proxy_clients(port, exclude_pids=(), own_pid=None):
    excluded = set(exclude_pids) | {os.getpid() if own_pid is None else own_pid}
    pids = [pid for pid in get_proxy_client_pids(port, own_pid) if pid not in excluded]
    for pid in pids:
        try:
            result = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                                    text=True, timeout=15,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode:
                detail = (result.stderr or result.stdout or "").strip()
                if detail:
                    # A process may have exited between the TCP snapshot and taskkill.
                    pass
        except (OSError, subprocess.TimeoutExpired) as error:
            raise RuntimeError("Could not terminate proxy client PID " + str(pid) + ": " + str(error)) from error

    remaining = [pid for pid in get_proxy_client_pids(port, own_pid) if pid not in excluded]
    if remaining:
        raise RuntimeError("Could not close every connected proxy application; still connected PID(s): "
                           + ", ".join(str(pid) for pid in remaining))
    return pids
