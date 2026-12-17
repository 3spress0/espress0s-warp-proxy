#imports
import asyncio
import concurrent.futures
import ctypes
import faulthandler
import logging
import logging.handlers
import math
import os
import queue
import socket
import subprocess
import sys
import webbrowser
from datetime import datetime
from pathlib import Path
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

import updates
from banner import print_banner
from config import DEFAULTS, load, resolve_config_path, save
from auto_rotate import AutoRotateScheduler
from proxy_processes import close_proxy_clients, get_proxy_client_pids
from launcher import executable_name, launch
from proxybridge import ProxyBridgeClient, ProxyBridgeError, ProxyBridgeNotInstalled
from proxybridge_installer import install_proxybridge
from connection_monitor import check_and_stop
from ip_diagnostics import warp_adapter, fetch_ip, fetch_ip_via_proxy, ipv6_prefix, compare_addresses
from proxy import LocalProxy
from warp import Warp, describe_mode, mode_is_local_proxy, mode_routes_traffic

APP_VERSION = "2.9.0"

#colours
BG = "#101615"
CARD = "#182120"
BORDER = "#26332f"
TEXT = "#e7f3ed"
MUTED = "#8fa59d"
FAINT = "#5f7a72"
GREEN = "#70e6b2"
AMBER = "#eabf79"
RED = "#f07178"
TRACK_OFF = "#33423e"

#DPI scale is computed once the Tk root exists; px() keeps drawing and
#geometry in logical units so the fixed-size custom widgets stay crisp
SCALE = 1.0

def px(value):
    return max(1, int(round(value * SCALE)))

#paths
CONFIG_PATH = resolve_config_path()
if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
    LOG_DIR = Path(os.environ["LOCALAPPDATA"]) / "Espress0-WARP-Proxy" / "logs"
else:
    LOG_DIR = Path.home() / ".espress0-warp-proxy" / "logs"
LOG_PATH = LOG_DIR / "app.log"
CRASH_PATH = LOG_DIR / "crash.log"

logger = logging.getLogger("espress0.warp_proxy")
crash_log = None
reported_crash = False

def setup_logging():
    global crash_log
    if logger.handlers:
        return
    logger.setLevel(logging.INFO)
    logger.propagate = False
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(LOG_PATH, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
        handler.setFormatter(formatter)
        logger.addHandler(handler)
        crash_log = open(CRASH_PATH, "a", encoding="utf-8", buffering=1)
        faulthandler.enable(file=crash_log, all_threads=True)
    except OSError:
        logger.addHandler(logging.NullHandler())

def log_uncaught(exc_type, exc, tb):
    #File log first: a windowed build has no console, so this is the only record.
    global reported_crash
    logger.critical("Unhandled exception", exc_info=(exc_type, exc, tb))
    if (reported_crash or "root" not in globals()
            or threading.current_thread() is not threading.main_thread()):
        return #Tk dialogs may only be created on the main thread
    reported_crash = True
    try:
        if root.winfo_exists():
            messagebox.showerror("Unexpected error", "An unexpected error occurred. Details were saved to:\n" + str(LOG_PATH))
    except Exception:
        pass #the error dialog itself must never mask the original failure

def acquire_single_instance():
    #Named mutex: a second copy would fight over the port and double-poll warp-cli.
    global _instance_handle
    if sys.platform != "win32":
        return
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel32.CreateMutexW(None, False, "Local\\Espress0WarpProxy")
        if not handle:
            return
        if ctypes.get_last_error() == 183: #ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            user32 = ctypes.windll.user32
            user32.MessageBoxW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint]
            user32.MessageBoxW(None, "Espress0's WARP Proxy is already running.", "WARP Proxy", 0x40)
            raise SystemExit(0)
        _instance_handle = handle
    except OSError:
        pass #if the mutex cannot be created, still let the app start

def enable_dpi_awareness():
    #Without this Windows bitmap-stretches the whole window on scaled displays.
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2) #per-monitor aware
        return
    except (AttributeError, OSError):
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware() #older Windows fallback
    except (AttributeError, OSError):
        pass

setup_logging()
sys.excepthook = log_uncaught
threading.excepthook = lambda args: log_uncaught(args.exc_type, args.exc_value, args.exc_traceback)
acquire_single_instance()
enable_dpi_awareness()
logger.info("Starting Espress0's WARP Proxy v%s; Python %s; frozen=%s",
            APP_VERSION, sys.version.split()[0], bool(getattr(sys, "frozen", False)))
logger.info("Settings file: %s", CONFIG_PATH)
logger.info("Log file: %s", LOG_PATH)

#vars
try:
    config = load(CONFIG_PATH)
    config_error = None
except (ValueError, OSError) as error:
    config = dict(DEFAULTS)
    config_error = str(error)

events = queue.Queue()
loop = asyncio.new_event_loop()
warp = Warp()
warp_status = "unknown"
last_status_error = None
cli_lock = None
operation_lock = None
ip_lock = None
status_probe_lock = None
status_cache_at = 0.0
STATUS_TTL = 2.0
connection_epoch = 0
session_ips = {"ipv4": None, "ipv6": None}
previous_ips = None
ip_pending = False
suppress_ip_refresh = False
last_ip_success = None
current_status = "unknown"
proxy_port = None
proxy_since = None
active_connections = 0
command_history = []
warp_command_busy = False
warp_mode = None
launched = [] #processes started through the launcher
launched_commands = {}
close_launched_apps = True #session toggle in the menu
reconnect_apps_mode = "follow" #follow, always or never
routing_mode = config["routing_mode"]
routing_mode_busy = False
launched_executables = {}
launched_modes = {}
port_value = config["port"]
proxy_only_previous_mode = None
proxy_only_previous_upstream = None
proxy_only_previous_upstream_known = False
tick = 0
toast_job = None
diag_win = None
output = None
log_entries = []
update_busy = False
auto_rotate_scheduler = None
auto_rotate_display = "Disabled"
auto_rotate_restore_proxy = False
auto_rotate_restore_port = None


#functions
def log(text):
    message = "[" + datetime.now().strftime("%H:%M:%S") + "] " + str(text)
    logger.info("%s", text)
    events.put(("log", message))
    if sys.stdout is not None:
        try:
            print(message, flush=True)
        except (OSError, UnicodeError, ValueError):
            pass #no console, no problem


def save_settings():
    config["port"] = port_value
    try:
        save(config, CONFIG_PATH)
    except OSError as error:
        log("Could not save settings: " + str(error))
        events.put(("toast", "Could not save settings"))


async def configure_auto_rotate_runtime(reset=False):
    global auto_rotate_scheduler
    if auto_rotate_scheduler is None:
        auto_rotate_scheduler = AutoRotateScheduler(
            config["auto_rotate_interval"], check_warp,
            lambda: len(proxy.tasks) if proxy.server is not None else (0 if routing_mode in ("proxy", "bridge") else None),
            lambda: config["auto_rotate_connection_mode"], auto_rotate_reconnect,
            lambda state, remaining: events.put(("auto_rotate", (state, remaining))), log,
            is_busy=lambda: bool(operation_lock and operation_lock.locked()) or routing_mode_busy or warp_command_busy
        )
    auto_rotate_scheduler.interval = config["auto_rotate_interval"]
    if config["auto_rotate_enabled"]:
        if auto_rotate_scheduler.failed and auto_rotate_scheduler.task is not None and not auto_rotate_scheduler.task.done():
            await auto_rotate_scheduler.task
        if not auto_rotate_scheduler.enabled or auto_rotate_scheduler.task is None or auto_rotate_scheduler.task.done():
            auto_rotate_scheduler.start()
        elif reset:
            auto_rotate_scheduler.reset()
    else:
        auto_rotate_scheduler.stop()


def submit(coroutine):
    future = asyncio.run_coroutine_threadsafe(coroutine, loop)

    def done(result):
        try:
            result.result()
        except (asyncio.CancelledError, concurrent.futures.CancelledError):
            pass
        except Exception as error:
            log("Error: " + str(error))

    future.add_done_callback(done)
    return future

async def check_warp(force=False):
    global warp_status, last_status_error, connection_epoch, previous_ips, session_ips, status_cache_at
    if cli_lock is None or status_probe_lock is None:
        return False
    #The watchdog probes every poll interval anyway; short-lived caching stops
    #each proxied connection from spawning another warp-cli process.
    if not force and loop.time() - status_cache_at < STATUS_TTL:
        return warp_status == "connected"
    async with status_probe_lock:
        if not force and loop.time() - status_cache_at < STATUS_TTL:
            return warp_status == "connected"
        try:
            async with cli_lock:
                status, detail = await asyncio.to_thread(warp.status)
            last_status_error = None
        except Exception as error:
            detail = str(error)
            status = "error"
            if detail != last_status_error:
                log("WARP status check failed: " + detail)
            last_status_error = detail
        status_cache_at = loop.time()

        if status != warp_status:
            old_status = warp_status
            if old_status == "connected" and status != "connected":
                previous_ips = session_ips.copy() #only checks from the connection that just ended
                session_ips = {"ipv4": None, "ipv6": None}
                connection_epoch += 1
                events.put(("ips_clear", None))
            warp_status = status
            events.put(("status", status))
            log("WARP status: " + detail)
            if status == "connected":
                connection_epoch += 1
                if not suppress_ip_refresh:
                    asyncio.create_task(refresh_ips())
        return status == "connected"


async def refresh_mode():
    global warp_mode
    try:
        async with cli_lock:
            mode = await asyncio.to_thread(warp.service_mode)
    except Exception as error:
        mode = None
        log("Could not read WARP mode: " + str(error))
    if mode != warp_mode:
        warp_mode = mode
        if mode and mode_routes_traffic(mode) is False:
            if proxy.upstream and mode_is_local_proxy(mode):
                log("WARP is in " + describe_mode(mode) + " mode (" + mode + "): proxy traffic uses the configured SOCKS5 upstream.")
            else:
                log("WARP is in " + describe_mode(mode) + " mode (" + mode + "): traffic from this app's proxy is not routed through WARP.")
        elif mode and proxy.upstream and mode_routes_traffic(mode) is True:
            log("WARP is in " + describe_mode(mode) + " mode (" + mode + "): the configured SOCKS5 upstream may not be available.")
        elif mode and mode_routes_traffic(mode) is True:
            log("WARP is in " + describe_mode(mode) + " mode (" + mode + "): all apps use WARP, not just this proxy.")
        elif mode:
            log("WARP mode: " + describe_mode(mode) + " (" + mode + ")")
    events.put(("mode", mode))


async def refresh_ips():
    global session_ips, ip_pending, last_ip_success
    if ip_lock is None:
        log("IP diagnostics are not ready yet")
        return
    if ip_lock.locked():
        ip_pending = True #recheck after the current run, especially after a quick reconnect
        return
    async with ip_lock:
        if not await check_warp():
            log("IP check skipped: WARP is not connected")
            return
        epoch = connection_epoch
        events.put(("ip_busy", True))
        try:
            await refresh_mode()
            via_proxy = bool(proxy.upstream and warp_mode and mode_is_local_proxy(warp_mode))
            if via_proxy and proxy.server is None:
                raise RuntimeError("Start the local proxy to check the WARP egress IP in Local proxy mode.")
            if via_proxy:
                port = proxy.server.sockets[0].getsockname()[1]
                adapter = {"name": "local proxy", "ipv6": []}
                path = "Local proxy 127.0.0.1:" + str(port)
                tasks = [asyncio.to_thread(fetch_ip_via_proxy, "127.0.0.1", port, socket.AF_INET),
                         asyncio.to_thread(fetch_ip_via_proxy, "127.0.0.1", port, socket.AF_INET6)]
            else:
                if proxy.upstream and warp_mode and mode_routes_traffic(warp_mode) is False:
                    raise RuntimeError("IP checks need a WARP tunnel adapter; WARP is in " + describe_mode(warp_mode) + " mode.")
                adapter = await asyncio.to_thread(warp_adapter)
                path = "WARP adapter " + str(adapter["name"])
                tasks = [asyncio.to_thread(fetch_ip, socket.AF_INET, adapter["index"]),
                         asyncio.to_thread(fetch_ip, socket.AF_INET6, adapter["index"])]
            if not await check_warp() or epoch != connection_epoch:
                raise RuntimeError("WARP changed while inspecting the adapter")
            result4, result6 = await asyncio.gather(*tasks, return_exceptions=True)
            if not await check_warp() or epoch != connection_epoch:
                raise RuntimeError("WARP changed during the IP check; results discarded")
            results = {}
            for name, value in (("ipv4", result4), ("ipv6", result6)):
                if isinstance(value, BaseException):
                    log(name.upper() + " check failed: " + str(value))
                    results[name] = None
                else:
                    results[name] = value
                    session_ips[name] = value
            if any(results.values()):
                last_ip_success = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            last_check = last_ip_success
            comparison = "No prior connection to compare"
            if previous_ips is not None:
                comparison = "IPv4: " + compare_addresses(previous_ips["ipv4"], results["ipv4"])
                comparison += "  |  IPv6: " + compare_addresses(previous_ips["ipv6"], results["ipv6"])
            events.put(("ips", {"ipv4": results["ipv4"], "ipv6": results["ipv6"],
                                "prefix": ipv6_prefix(results["ipv6"]) if results["ipv6"] else None,
                                "adapter": ", ".join(adapter["ipv6"]) or ("Not inspected" if via_proxy else "Unavailable"),
                                "path": path,
                                "time": last_check, "comparison": comparison}))
            log("IP check finished " + ("through the local proxy." if via_proxy else "on adapter " + str(adapter["name"]) + "."))
        except Exception as error:
            log("IP check failed: " + str(error))
            events.put(("ip_error", str(error)))
        finally:
            events.put(("ip_busy", False))
            if ip_pending:
                ip_pending = False
                if warp_status == "connected":
                    asyncio.get_running_loop().call_soon(lambda: asyncio.create_task(refresh_ips()))


def refresh_button():
    submit(refresh_ips())


proxy = LocalProxy(check_warp, log, upstream=config["upstream_socks5"])
configured_upstream = proxy.upstream #what to restore if the app did not make the switch
bridge = ProxyBridgeClient(log)

async def initialize():
    global cli_lock, operation_lock, ip_lock, status_probe_lock
    cli_lock = asyncio.Lock()
    operation_lock = asyncio.Lock()
    ip_lock = asyncio.Lock()
    status_probe_lock = asyncio.Lock()
    try:
        commands = await asyncio.to_thread(warp.discover)
        log("CLI: " + str(warp.path))
        log("Discovered commands: " + (", ".join(sorted(commands)) or "(none)"))
        log("CLI help:\n" + warp.discovery)
    except Exception as error:
        log("CLI discovery failed: " + str(error))

    if proxy.upstream:
        log("SOCKS5 upstream enabled: socks5://" + proxy.upstream[0] + ":" + str(proxy.upstream[1]))

    await refresh_mode()
    await configure_auto_rotate_runtime()
    if routing_mode in ("proxy", "bridge") and warp_mode and mode_is_local_proxy(warp_mode):
        proxy.upstream = ("127.0.0.1", config["warp_proxy_port"])
        log("Routing mode " + routing_mode_label(routing_mode) + ": local proxy upstream set to WARP SOCKS5.")

    while True:
        await check_and_stop(lambda: check_warp(force=True), proxy, lambda: stop_proxy(automatic=True), log)
        await cleanup_bridge_routes()
        events.put(("metrics", len(proxy.tasks)))
        await asyncio.sleep(config["poll_seconds"])

async def warp_action(command):
    if cli_lock is None or operation_lock is None:
        log("WARP discovery is not ready yet")
        return
    if operation_lock.locked():
        log("A WARP command is already in progress")
        return
    async with operation_lock:
        events.put(("warp_busy", True))
        try:
            if command == "disconnect":
                await stop_proxy()
            try:
                async with cli_lock:
                    result = await asyncio.to_thread(warp.invoke, command)
                log("WARP " + command + ": " + result)
            except Exception as error:
                log("WARP " + command + " failed: " + str(error))
            await check_warp(force=True)
        finally:
            events.put(("warp_busy", False))



async def wait_for_status(expected, timeout):
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        await check_warp(force=True)
        if warp_status == expected:
            return True
        await asyncio.sleep(0.5)
    return False


def should_restart_launched_apps(proxy_was_running):
    return proxy_was_running and (reconnect_apps_mode == "always"
                                  or (reconnect_apps_mode == "follow" and close_launched_apps))


async def reconnect_action(close_connected_apps=False, automatic=False, check_ip=True, restore_proxy=False, restore_port=None):
    # Disconnect -> wait -> connect -> wait -> restart the proxy -> check the new egress IP.
    global suppress_ip_refresh
    if cli_lock is None or operation_lock is None:
        log("WARP discovery is not ready yet")
        return False
    if operation_lock.locked():
        log("A WARP command is already in progress")
        events.put(("toast", "WARP is busy"))
        return False
    succeeded = False
    async with operation_lock:
        suppress_ip_refresh = True
        events.put(("warp_busy", True))
        proxy_was_running = proxy.server is not None
        active_apps = alive_launched()
        restore_local_proxy = proxy_was_running or restore_proxy or (bool(active_apps) and routing_mode in ("proxy", "bridge"))
        proxy_was_port = proxy.server.sockets[0].getsockname()[1] if proxy_was_running else restore_port if restore_proxy else port_value if restore_local_proxy else None
        reconnect_apps = restore_local_proxy or routing_mode == "full"
        restart_launched = should_restart_launched_apps(reconnect_apps)
        apps_to_restart = []
        try:
            connected_pids = set()
            if close_connected_apps and proxy_was_running:
                proxy_port_value = proxy.server.sockets[0].getsockname()[1]
                connected_pids = set(await asyncio.to_thread(get_proxy_client_pids, proxy_port_value))
                managed_pids = {process.pid for process in active_apps}
                closed_external = await asyncio.to_thread(close_proxy_clients, proxy_port_value, managed_pids)
                if closed_external:
                    log("Closed " + str(len(closed_external)) + " external application(s) connected to the local proxy.")
                elif not connected_pids:
                    log("No connected applications were found on the local proxy.")
            elif close_connected_apps:
                if routing_mode == "full":
                    log("No local proxy listener is running; EWP cannot identify device-wide Full WARP applications.")
                else:
                    log("No local proxy listener is running; no EWP proxy applications can be identified.")

            for process in active_apps:
                connected = process.pid in connected_pids
                if not restart_launched and not (close_connected_apps and connected):
                    continue
                command = launched_commands.get(process)
                if restart_launched and not command:
                    log("Could not relaunch process " + str(process.pid) + ": original command was not recorded.")
                    if not (close_connected_apps and connected):
                        continue
                if not await asyncio.to_thread(kill_tree, process):
                    raise RuntimeError("Could not confirm process " + str(process.pid) + " exited; reconnect was aborted before disconnecting WARP.")
                launched_commands.pop(process, None)
                launched_executables.pop(process, None)
                launched_modes.pop(process, None)
                if restart_launched and command:
                    apps_to_restart.append(command)
                elif close_connected_apps and connected:
                    log("Closed connected EWP-launched process " + str(process.pid) + "; it will not be restarted.")
            if active_apps:
                await cleanup_bridge_routes()
                if apps_to_restart:
                    log("Closed " + str(len(apps_to_restart)) + " launched app(s) for restart after WARP reconnect.")
                remaining_apps = [process for process in active_apps if process.poll() is None]
                if remaining_apps:
                    if routing_mode == "bridge":
                        log(str(len(remaining_apps)) + " Bridge-routed app(s) remain open; their TCP connections stay intercepted but cannot connect while the local proxy restarts.")
                    elif routing_mode == "full":
                        log(str(len(remaining_apps)) + " launched app(s) remain open and may use the normal connection while WARP reconnects.")
                    else:
                        log(str(len(remaining_apps)) + " launched app(s) were left running and may connect directly while the local proxy reconnects.")
            if proxy_was_running:
                await stop_proxy(close_apps=False)
            if await check_warp(force=True):
                log("Reconnecting WARP to request a new egress IP.")
                async with cli_lock:
                    result = await asyncio.to_thread(warp.invoke, "disconnect")
                log("WARP disconnect: " + result)
                if not await wait_for_status("disconnected", 45):
                    raise RuntimeError("WARP did not report disconnected within 45 seconds")
            async with cli_lock:
                result = await asyncio.to_thread(warp.invoke, "connect")
            log("WARP connect: " + result)
            if not await wait_for_status("connected", 60):
                raise RuntimeError("WARP did not report connected within 60 seconds")
            if restore_local_proxy and proxy_was_port is not None:
                await start_proxy(proxy_was_port)
                if proxy.server is None:
                    raise RuntimeError("The local proxy did not restart")
            if apps_to_restart:
                for command in apps_to_restart:
                    try:
                        await launch_app(command)
                    except Exception as error:
                        log("Could not relaunch app: " + str(error))
            events.put(("toast", "Reconnected"))
            succeeded = True
        except Exception as error:
            log("Reconnect failed: " + str(error))
            if apps_to_restart:
                log(str(len(apps_to_restart)) + " launched app(s) could not be restarted because the proxy did not recover.")
            events.put(("toast", "Reconnect failed - see diagnostics"))
        finally:
            suppress_ip_refresh = False
            events.put(("warp_busy", False))
    if succeeded and not automatic and auto_rotate_scheduler is not None:
        auto_rotate_scheduler.reset()
    if check_ip:
        await refresh_ips()
    return succeeded


async def auto_rotate_reconnect():
    global auto_rotate_restore_proxy, auto_rotate_restore_port
    if proxy.server is not None:
        auto_rotate_restore_proxy = True
        auto_rotate_restore_port = proxy.server.sockets[0].getsockname()[1]
    succeeded = await reconnect_action(
        close_connected_apps=config["auto_rotate_connection_mode"] == "close",
        automatic=True, check_ip=config["auto_rotate_verify_ip"],
        restore_proxy=auto_rotate_restore_proxy, restore_port=auto_rotate_restore_port
    )
    if succeeded:
        auto_rotate_restore_proxy = False
        auto_rotate_restore_port = None
    return succeeded


async def proxy_only_action(target_mode=None):
    # Switch between WARP's system-wide tunnel and Local proxy mode. In Local
    # proxy mode only traffic sent to this app's HTTP proxy reaches WARP.
    global proxy_only_previous_mode, proxy_only_previous_upstream, proxy_only_previous_upstream_known, suppress_ip_refresh
    if cli_lock is None or operation_lock is None:
        log("WARP discovery is not ready yet")
        return
    if operation_lock.locked():
        log("A WARP command is already in progress")
        events.put(("toast", "WARP is busy"))
        return
    async with operation_lock:
        await refresh_mode()
        if not warp_mode:
            log("Cannot switch WARP mode: the current mode could not be read")
            events.put(("toast", "Could not read WARP mode"))
            return
        suppress_ip_refresh = True
        events.put(("warp_busy", True))
        proxy_was_running = proxy.server is not None
        proxy_was_port = proxy.server.sockets[0].getsockname()[1] if proxy_was_running else None
        previous_mode = warp_mode
        previous_upstream = proxy.upstream
        enabling = not mode_is_local_proxy(warp_mode)
        restored = False
        try:
            if proxy_was_running:
                await stop_proxy()
            if await check_warp(force=True):
                async with cli_lock:
                    result = await asyncio.to_thread(warp.invoke, "disconnect")
                log("WARP disconnect: " + result)
                if not await wait_for_status("disconnected", 45):
                    raise RuntimeError("WARP did not report disconnected within 45 seconds")
            if enabling:
                async with cli_lock:
                    result = await asyncio.to_thread(warp.set_mode, "proxy")
                log("WARP mode proxy: " + result)
                proxy.upstream = ("127.0.0.1", config["warp_proxy_port"])
                proxy_only_previous_mode = previous_mode
                proxy_only_previous_upstream = previous_upstream
                proxy_only_previous_upstream_known = True
                log("Local proxy upstream: socks5://127.0.0.1:" + str(config["warp_proxy_port"]))
            else:
                target = target_mode or proxy_only_previous_mode or "warp"
                async with cli_lock:
                    result = await asyncio.to_thread(warp.set_mode, target)
                log("WARP mode " + target + ": " + result)
                if proxy_only_previous_upstream_known:
                    proxy.upstream = proxy_only_previous_upstream
                else:
                    proxy.upstream = configured_upstream
                proxy_only_previous_mode = None
                proxy_only_previous_upstream = None
                proxy_only_previous_upstream_known = False
                if proxy.upstream:
                    log("Local proxy upstream restored: socks5://" + proxy.upstream[0] + ":" + str(proxy.upstream[1]))
                else:
                    log("Local proxy upstream cleared; proxied traffic uses normal Windows routing.")
            async with cli_lock:
                result = await asyncio.to_thread(warp.invoke, "connect")
            log("WARP connect: " + result)
            if not await wait_for_status("connected", 60):
                raise RuntimeError("WARP did not report connected within 60 seconds")
            await refresh_mode()
            if enabling and not (warp_mode and mode_is_local_proxy(warp_mode)):
                raise RuntimeError("WARP did not enter Local proxy mode")
            if not enabling and warp_mode and mode_is_local_proxy(warp_mode):
                raise RuntimeError("WARP did not leave Local proxy mode")
            if proxy_was_running and proxy_was_port is not None:
                await start_proxy(proxy_was_port)
                if proxy.server is None:
                    raise RuntimeError("The local proxy did not restart")
            if enabling and not proxy_was_running:
                log("Proxy-only WARP enabled. Start the local proxy to use it.")
            events.put(("toast", "Proxy-only WARP enabled" if enabling else "Full-tunnel WARP restored"))
        except Exception as error:
            log("WARP mode switch failed: " + str(error))
            events.put(("toast", "WARP mode switch failed - see diagnostics"))
            try:
                async with cli_lock:
                    result = await asyncio.to_thread(warp.set_mode, previous_mode)
                log("WARP mode restore " + previous_mode + ": " + result)
                proxy.upstream = previous_upstream
                async with cli_lock:
                    result = await asyncio.to_thread(warp.invoke, "connect")
                log("WARP connect: " + result)
                if await wait_for_status("connected", 60):
                    await refresh_mode()
                    restored = True
            except Exception as restore_error:
                log("Could not restore the previous WARP mode: " + str(restore_error))
            finally:
                proxy_only_previous_mode = None
                proxy_only_previous_upstream = None
                proxy_only_previous_upstream_known = False
            if restored and proxy_was_running and proxy_was_port is not None and proxy.server is None:
                await start_proxy(proxy_was_port)
        finally:
            suppress_ip_refresh = False
            events.put(("warp_busy", False))
    if proxy.server is not None or not (warp_mode and mode_is_local_proxy(warp_mode)):
        await refresh_ips()


async def start_proxy(port):
    try:
        await refresh_mode()
        if warp_mode and mode_is_local_proxy(warp_mode) and not proxy.upstream:
            proxy.upstream = ("127.0.0.1", config["warp_proxy_port"])
            log("WARP Local proxy mode: using socks5://127.0.0.1:" + str(config["warp_proxy_port"]) + " as the proxy upstream.")
        host, actual_port = await proxy.start("127.0.0.1", port)
        events.put(("proxy", actual_port))
        via = (" via SOCKS5 " + proxy.upstream[0] + ":" + str(proxy.upstream[1])) if proxy.upstream else ""
        log("Proxy started at http://" + host + ":" + str(actual_port) + via)
    except Exception as error:
        log("Could not start proxy: " + str(error))
        events.put(("toast", "Could not start proxy"))

def alive_launched():
    for process in launched:
        if process.poll() is not None:
            launched_commands.pop(process, None)
            launched_executables.pop(process, None)
            launched_modes.pop(process, None)
    launched[:] = [process for process in launched if process.poll() is None] #exited ones can't have their pid reused against us
    return list(launched)


async def cleanup_bridge_routes():
    active = {name.casefold() for process, name in launched_executables.items()
              if process.poll() is None and launched_modes.get(process) == "bridge"}
    for name in list(bridge.rules):
        if name not in active:
            try:
                await asyncio.to_thread(bridge.remove_route, name)
            except Exception as error:
                log("Could not remove inactive ProxyBridge rule for " + name + ": " + str(error))
    if not active and not bridge.rules and bridge.connected:
        await asyncio.to_thread(bridge.close)

def kill_tree(process):
    if process.poll() is not None:
        return True
    try:
        if os.name == "nt":
            result = subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, timeout=10,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode and process.poll() is None:
                log("taskkill could not close process " + str(process.pid) + ": " + result.stderr.decode(errors="replace").strip())
        else:
            process.kill()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            log("Process " + str(process.pid) + " is still running after the close request.")
            return False
        return process.poll() is not None
    except Exception as error:
        log("Could not close process " + str(process.pid) + ": " + str(error))
        return process.poll() is not None

async def close_launched(force=False):
    alive = alive_launched()
    if not alive:
        return
    if not close_launched_apps and not force:
        warning = ("ProxyBridge will keep intercepting matching TCP traffic, but connections will fail while the local proxy is stopped."
                   if routing_mode == "bridge" else "Launched apps are still running and may now connect directly.")
        log(str(len(alive)) + " launched app(s) were left running. " + warning)
        events.put(("toast", "Launched apps remain open"))
        return
    failed = []
    for process in alive:
        if not await asyncio.to_thread(kill_tree, process):
            failed.append(str(process.pid))
            continue
        launched_commands.pop(process, None)
        launched_executables.pop(process, None)
        launched_modes.pop(process, None)
    await cleanup_bridge_routes()
    if failed:
        log("Could not confirm termination of process(es): " + ", ".join(failed) + ". Their ProxyBridge rules were retained.")
        events.put(("toast", "Some apps are still running; see diagnostics"))
        raise RuntimeError("Could not terminate all launched applications")
    log("Closed " + str(len(alive)) + " launched app(s).")
    events.put(("toast", "Closed " + str(len(alive)) + " launched app(s)"))

async def stop_proxy(automatic=False, close_apps=True):
    was_running = proxy.server is not None
    await proxy.stop()
    events.put(("proxy", None))
    if was_running:
        log("Proxy stopped")
    if automatic:
        #A WARP status blip should not force-kill the user's apps. Warn instead;
        #manual stops and quitting still close them (after confirmation).
        if alive_launched():
            if routing_mode == "bridge":
                log("WARP changed unexpectedly; ProxyBridge still intercepts selected TCP traffic, but the local proxy is unavailable.")
                events.put(("toast", "WARP changed • Bridge connections paused"))
            else:
                log("WARP changed unexpectedly; launched apps were left running and may now connect directly.")
                events.put(("toast", "WARP changed • launched apps may go direct"))
        return
    if close_apps:
        await close_launched(force=routing_mode == "bridge")



async def launch_app(command):
    if routing_mode_busy:
        events.put(("toast", "Routing mode is changing"))
        return
    if not await check_warp(force=True):
        log("Cannot launch: WARP is not connected.")
        events.put(("toast", "Connect WARP first"))
        return
    if routing_mode in ("proxy", "bridge"):
        if not proxy.server or not (warp_mode and mode_is_local_proxy(warp_mode)):
            log("Cannot launch: Proxy or ProxyBridge mode needs WARP Local proxy mode and the EWP local proxy running.")
            events.put(("toast", "Start the local proxy in WARP Proxy mode"))
            return
        port = proxy.server.sockets[0].getsockname()[1]
    else:
        if not warp_mode or mode_routes_traffic(warp_mode) is not True:
            log("Cannot launch: Full WARP mode needs a WARP tunnel mode.")
            events.put(("toast", "Switch WARP to full-tunnel mode"))
            return
        port = None
    if routing_mode == "bridge":
        try:
            executable = executable_name(command)
            if not executable.casefold().endswith(".exe"):
                raise ProxyBridgeError("ProxyBridge mode needs a direct .exe command. Browse to the executable instead of using a shell script.")
            await asyncio.to_thread(bridge.ensure_route, executable, port)
        except Exception as error:
            log("ProxyBridge launch preparation failed: " + str(error))
            try:
                await asyncio.to_thread(bridge.close)
            except Exception as cleanup_error:
                log("Could not clean up ProxyBridge after launch preparation failed: " + str(cleanup_error))
            events.put(("toast", "ProxyBridge unavailable - see diagnostics"))
            return
    else:
        try:
            executable = executable_name(command)
        except Exception as error:
            log("Could not resolve launch executable: " + str(error))
            events.put(("toast", "Invalid launch command"))
            return
    try:
        process = launch(command, port, use_proxy_env=(routing_mode == "proxy"),
                         clear_proxy_env=(routing_mode == "bridge"))
        launched.append(process)
        launched_commands[process] = command.strip()
        launched_executables[process] = executable
        launched_modes[process] = routing_mode
        if routing_mode == "proxy":
            log("Launched child process " + str(process.pid) + " with EWP proxy environment.")
        elif routing_mode == "bridge":
            log("Launched child process " + str(process.pid) + "; ProxyBridge routes " + executable + " TCP traffic through EWP.")
        else:
            log("Launched child process " + str(process.pid) + " through the full WARP tunnel.")
        events.put(("history", command.strip()))
        config["command"] = command.strip()
        save_settings()
        events.put(("toast", "Launched"))
    except Exception as error:
        if routing_mode == "bridge":
            try:
                if not any(name.casefold() == executable.casefold() and proc.poll() is None
                           for proc, name in launched_executables.items()):
                    await asyncio.to_thread(bridge.remove_route, executable)
                    await cleanup_bridge_routes()
            except Exception as cleanup_error:
                log("Could not remove unused ProxyBridge rule: " + str(cleanup_error))
        log("Launch failed: " + str(error))
        events.put(("toast", "Launch failed - see diagnostics"))


async def update_check():
    global update_busy
    if update_busy:
        events.put(("toast", "Update check already running"))
        return
    update_busy = True
    log("Checking GitHub for updates\u2026")
    try:
        info = await asyncio.to_thread(updates.fetch_latest)
        tag, url = info["tag"], info["url"]
        if not tag or not url:
            raise ValueError("No release information returned")
        if updates.is_newer(tag, APP_VERSION):
            log("Update available: " + tag + " (running v" + APP_VERSION + ")")
            events.put(("update", (tag, url)))
        else:
            log("Update check: up to date (latest " + tag + ")")
            events.put(("toast", "Up to date"))
    except Exception as error:
        log("Update check failed: " + str(error))
        events.put(("toast", "Update check failed"))
    finally:
        update_busy = False


#smooth drawing: Tk's canvas has no anti-aliasing, so switches and cards are rendered
#as images with per-pixel edge coverage (stdlib only, cached after the first frame)
def hex_rgb(value):
    return tuple(int(value[i:i + 2], 16) for i in (1, 3, 5))

def mix(a, b, t):
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)

def to_hex(rgb):
    return "#%02x%02x%02x" % (int(rgb[0] + 0.5), int(rgb[1] + 0.5), int(rgb[2] + 0.5))

def coverage(distance):
    #signed distance in px -> how much of this pixel is inside the shape
    return min(1.0, max(0.0, 0.5 - distance))

def box_distance(px, py, cx, cy, hx, hy, radius):
    #signed distance to a rounded box (a capsule when radius == half the height)
    qx = abs(px - cx) - (hx - radius)
    qy = abs(py - cy) - (hy - radius)
    return math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - radius

def image_from_rows(width, height, rows):
    image = tk.PhotoImage(width=width, height=height)
    image.put(" ".join("{" + " ".join(row) + "}" for row in rows))
    return image

_shape_cache = {}

def rounded_image(width, height, radius, fill, bg, border=None):
    key = ("round", width, height, radius, fill, bg, border)
    if key not in _shape_cache:
        fill_rgb, bg_rgb = hex_rgb(fill), hex_rgb(bg)
        border_rgb = hex_rgb(border) if border else None
        rows = []
        for y in range(height):
            row = []
            for x in range(width):
                d = box_distance(x + 0.5, y + 0.5, width / 2, height / 2, width / 2, height / 2, radius)
                colour = fill_rgb
                if border_rgb:
                    colour = mix(border_rgb, fill_rgb, coverage(d + 1.0))
                row.append(to_hex(mix(bg_rgb, colour, coverage(d))))
            rows.append(row)
        _shape_cache[key] = image_from_rows(width, height, rows)
    return _shape_cache[key]

def switch_base(width, height, track, bg):
    key = ("base", width, height, track, bg)
    if key not in _shape_cache:
        track_rgb, bg_rgb = hex_rgb(track), hex_rgb(bg)
        rows = [[mix(bg_rgb, track_rgb, coverage(box_distance(x + 0.5, y + 0.5, width / 2, height / 2, width / 2, height / 2, height / 2)))
                 for x in range(width)] for y in range(height)]
        _shape_cache[key] = rows
    return _shape_cache[key]

STEPS = 24 #knob positions rendered per colour; plenty for a smooth slide

def switch_frame(width, height, track, knob, bg, step):
    key = ("switch", width, height, track, knob, bg, step)
    if key not in _shape_cache:
        base = switch_base(width, height, track, bg)
        pad = max(3, height // 9)
        radius = (height - 2 * pad) / 2
        cx = pad + radius + (step / STEPS) * (width - 2 * pad - 2 * radius)
        cy = height / 2
        knob_rgb = hex_rgb(knob)
        rows = []
        for y in range(height):
            row = []
            for x in range(width):
                colour = base[y][x]
                if abs(x + 0.5 - cx) < radius + 4:
                    shadow = max(0.0, 1.0 - (math.hypot(x + 0.5 - cx, y - 0.7 - cy) - radius - 0.5) / 3.0)
                    if shadow > 0:
                        colour = mix(colour, (0, 0, 0), 0.28 * min(1.0, shadow))
                    colour = mix(colour, knob_rgb, coverage(math.hypot(x + 0.5 - cx, y + 0.5 - cy) - radius))
                row.append(to_hex(colour))
            rows.append(row)
        _shape_cache[key] = image_from_rows(width, height, rows)
    return _shape_cache[key]

class Switch(tk.Label):
    #pill toggle; states: off / on / busy (knob sways while WARP is changing state)
    def __init__(self, parent, width, height, bg, command):
        super().__init__(parent, bg=bg, borderwidth=0, highlightthickness=2, highlightbackground=bg,
                         highlightcolor=GREEN, cursor="hand2", takefocus=True)
        self.w, self.h, self.backdrop, self.command = px(width), px(height), bg, command
        self.state, self.dim = "off", False
        self.track, self.knob = TRACK_OFF, "#ffffff"
        self.pos = self.target = 0.0
        self.phase, self.job = 0.0, None
        self.bind("<Button-1>", lambda e: self.command())
        self.bind("<Return>", lambda e: self.command())
        self.bind("<space>", lambda e: self.command())
        self.bind("<FocusIn>", lambda e: self.configure(highlightbackground=GREEN))
        self.bind("<FocusOut>", lambda e: self.configure(highlightbackground=bg))
        self.draw()

    def set(self, state, dim=False):
        self.state, self.dim = state, dim
        self.track = {"on": GREEN, "busy": AMBER}.get(state, "#26332f" if dim else TRACK_OFF)
        self.knob = "#7d918a" if dim and state == "off" else "#ffffff"
        self.target = 1.0 if state == "on" else 0.0
        self.step()

    def draw(self):
        frame = switch_frame(self.w, self.h, self.track, self.knob, self.backdrop, round(min(1.0, max(0.0, self.pos)) * STEPS))
        self.configure(image=frame)
        self.image_ref = frame

    def step(self):
        if self.job:
            self.after_cancel(self.job)
            self.job = None
        if self.state == "busy":
            self.phase += 0.2
            self.pos = 0.5 + 0.45 * math.sin(self.phase)
            self.draw()
            self.job = self.after(35, self.step)
            return
        diff = self.target - self.pos
        if abs(diff) < 0.03:
            self.pos = self.target
        else:
            self.pos += diff * 0.3
            self.job = self.after(16, self.step)
        self.draw()

#loading spinner: a ring with a fading tail, rendered with the same edge coverage as the switches
SPIN_STEPS = 18

def spinner_frame(size, step):
    key = ("spin", size, step)
    if key not in _shape_cache:
        bg_rgb, fg_rgb = hex_rgb(BG), hex_rgb(GREEN)
        centre, radius, half = size / 2, size / 2 - 3.0, 1.6
        head = step / SPIN_STEPS * 2 * math.pi
        rows = []
        for y in range(size):
            row = []
            for x in range(size):
                dx, dy = x + 0.5 - centre, y + 0.5 - centre
                ring = coverage(abs(math.hypot(dx, dy) - radius) - half)
                behind = (head - math.atan2(dy, dx)) % (2 * math.pi)
                tail = max(0.0, 1.0 - behind / (1.7 * math.pi))
                row.append(to_hex(mix(bg_rgb, fg_rgb, ring * (0.14 + 0.86 * tail))))
            rows.append(row)
        _shape_cache[key] = image_from_rows(size, size, rows)
    return _shape_cache[key]

ip_busy_state = False
spin_step = 0
spin_job = None

def spin_tick():
    global spin_step, spin_job
    spin_job = None
    if not ip_busy_state:
        ip_spinner.configure(image=spinner_blank)
        return
    if ip_win.winfo_viewable(): #no point drawing while the window is hidden
        ip_spinner.configure(image=spinner_frame(px(26), spin_step))
        spin_step = (spin_step + 1) % SPIN_STEPS
    spin_job = root.after(55, spin_tick)

def set_ip_busy(busy):
    global ip_busy_state
    ip_busy_state = busy
    refresh_ip_button.state(["disabled"] if busy else ["!disabled"])
    reconnect_ip_button.state(["disabled"] if busy else ["!disabled"])
    refresh_ip_button.config(text="Checking\u2026" if busy else "Check IPs", style="TButton" if busy else "Accent.TButton")
    if busy:
        ip_error_text.set("")
        for var in (ipv4_text, ipv6_text, prefix_text, adapter_text, path_text):
            var.set("Checking\u2026")
        if spin_job is None:
            spin_tick()

#UI actions (Tk thread)
def confirm_close_connections(title):
    parts = []
    if active_connections:
        parts.append("active proxy connections will be closed")
    apps = len(alive_launched())
    if apps:
        if close_launched_apps or routing_mode == "bridge":
            parts.append(str(apps) + (" Bridge-routed app(s) will be closed" if routing_mode == "bridge"
                                      else " launched app(s) will be closed"))
        else:
            parts.append(str(apps) + " launched app(s) will remain open and may connect directly")
    return not parts or messagebox.askyesno(title, ". ".join(parts).capitalize() + ". Continue?")

def toggle_close_launched():
    global close_launched_apps
    close_launched_apps = not close_launched_apps
    toast("Launched apps close with the proxy" if close_launched_apps else "Launched apps stay open (may go direct)")

def reconnect_apps_label():
    return {"follow": "Follow toggle", "always": "Always", "never": "Never"}[reconnect_apps_mode]

def toggle_reconnect_apps():
    global reconnect_apps_mode
    modes = ("follow", "always", "never")
    reconnect_apps_mode = modes[(modes.index(reconnect_apps_mode) + 1) % len(modes)]
    toast("Reconnect apps: " + reconnect_apps_label())

def routing_mode_label(mode):
    return {"proxy": "Proxy", "full": "Full WARP", "bridge": "ProxyBridge"}[mode]


def routing_mode_ready(mode):
    if mode == "full":
        return current_status == "connected" and warp_mode and mode_routes_traffic(warp_mode) is True
    return current_status == "connected" and warp_mode and mode_is_local_proxy(warp_mode) and proxy.server is not None


def open_routing_mode():
    if routing_mode_busy or warp_command_busy or current_status in ("connecting", "disconnecting"):
        toast("WARP is busy")
        return
    win = dark_window("Routing mode", "500x330")
    win.resizable(False, False)
    tk.Label(win, text="Choose how EWP-launched apps are routed", bg=BG, fg=TEXT,
             font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=20, pady=(18, 8))
    choice = tk.StringVar(value=routing_mode)
    options = [
        ("proxy", "Proxy", "Uses EWP's local HTTP proxy through proxy environment variables. Apps can ignore them."),
        ("full", "Full WARP", "Uses the Cloudflare WARP tunnel for all device traffic, not only EWP-launched apps."),
        ("bridge", "ProxyBridge", "Intercepts TCP connections by executable name, even when the app ignores proxy settings. UDP and DNS may go direct."),
    ]
    for value, label, description in options:
        row = tk.Frame(win, bg=BG)
        row.pack(fill="x", padx=20, pady=5)
        ttk.Radiobutton(row, text=label, value=value, variable=choice).pack(anchor="w")
        tk.Label(row, text=description, bg=BG, fg=MUTED, font=("Segoe UI", 9),
                 justify="left", wraplength=440).pack(anchor="w", padx=(24, 0), pady=(2, 0))

    def apply():
        target = choice.get()
        if target == routing_mode and routing_mode_ready(target):
            win.destroy()
            return
        apps = len(alive_launched())
        messages = []
        if apps:
            messages.append(str(apps) + " EWP-launched app(s) will be closed before switching.")
        if active_connections:
            messages.append(str(active_connections) + " active proxy connection(s) will be closed.")
        messages.append("WARP mode and the local proxy will be adjusted to match the selected routing mode.")
        if not messagebox.askyesno("Change routing mode", "\n\n".join(messages) + "\n\nContinue?"):
            return
        submit(change_routing_mode(target))
        win.destroy()

    ttk.Button(win, text="Apply", style="Accent.TButton", command=apply).pack(anchor="e", padx=20, pady=(12, 16))
    win.bind("<Escape>", lambda e: win.destroy())


async def change_routing_mode(target):
    global routing_mode, routing_mode_busy
    if target not in ("proxy", "full", "bridge") or (target == routing_mode and routing_mode_ready(target)):
        return
    if routing_mode_busy or warp_command_busy or operation_lock is None or operation_lock.locked():
        events.put(("toast", "WARP is busy"))
        return
    routing_mode_busy = True
    previous = routing_mode
    try:
        if target == "bridge":
            try:
                await asyncio.to_thread(bridge.connect)
                await asyncio.to_thread(bridge.close)
            except ProxyBridgeNotInstalled:
                approval = concurrent.futures.Future()
                events.put(("bridge_install_prompt", approval))
                if not await asyncio.wrap_future(approval):
                    raise RuntimeError("ProxyBridge installation was declined")
                log("Downloading and verifying the official ProxyBridge installer...")
                await asyncio.to_thread(install_proxybridge)
                completed = concurrent.futures.Future()
                events.put(("bridge_install_complete", completed))
                await asyncio.wrap_future(completed)
                await asyncio.to_thread(bridge.connect)
                await asyncio.to_thread(bridge.close)
            log("ProxyBridge service preflight passed. WinDivert is checked when the first app is launched.")
        await close_launched(force=True)
        await cleanup_bridge_routes()
        if proxy.server is not None:
            await stop_proxy(close_apps=False)
        await refresh_mode()
        if target in ("proxy", "bridge"):
            if not (warp_mode and mode_is_local_proxy(warp_mode)):
                await proxy_only_action()
                await refresh_mode()
            if not await check_warp(force=True):
                async with cli_lock:
                    result = await asyncio.to_thread(warp.invoke, "connect")
                log("WARP connect: " + result)
                if not await wait_for_status("connected", 60):
                    raise RuntimeError("WARP did not report connected within 60 seconds")
                await refresh_mode()
            if not (warp_mode and mode_is_local_proxy(warp_mode)):
                raise RuntimeError("WARP did not enter Local proxy mode")
            proxy.upstream = ("127.0.0.1", config["warp_proxy_port"])
            if proxy.server is None:
                await start_proxy(port_value)
            if proxy.server is None:
                raise RuntimeError("The EWP local proxy did not start")
        else:
            if warp_mode and mode_is_local_proxy(warp_mode):
                await proxy_only_action()
                await refresh_mode()
            if not warp_mode or mode_routes_traffic(warp_mode) is not True:
                raise RuntimeError("WARP is not in a full-tunnel mode. Select Traffic and DNS or Traffic only in WARP settings.")
            if not await check_warp(force=True):
                async with cli_lock:
                    result = await asyncio.to_thread(warp.invoke, "connect")
                log("WARP connect: " + result)
                if not await wait_for_status("connected", 60):
                    raise RuntimeError("WARP did not report connected within 60 seconds")
            if proxy.server is not None:
                await stop_proxy(close_apps=False)
        if previous == "bridge" and target != "bridge" and bridge.connected:
            await asyncio.to_thread(bridge.close)
        routing_mode = target
        config["routing_mode"] = target
        save_settings()
        events.put(("routing_mode", target))
        events.put(("toast", "Routing mode: " + routing_mode_label(target)))
        log("Routing mode changed from " + routing_mode_label(previous) + " to " + routing_mode_label(target) + ".")
    except Exception as error:
        log("Routing mode change failed: " + str(error))
        events.put(("toast", "Routing mode change failed - see diagnostics"))
    finally:
        routing_mode_busy = False


def warp_toggle():
    if routing_mode_busy or warp_command_busy or current_status in ("connecting", "disconnecting"):
        toast("WARP is busy")
        return
    if current_status == "connected":
        if confirm_close_connections("Disconnect WARP"):
            submit(warp_action("disconnect"))
    else:
        submit(warp_action("connect"))

def confirm_reconnect():
    apps = alive_launched()
    restore_local_proxy = proxy_port is not None or (bool(apps) and routing_mode in ("proxy", "bridge"))
    restart_apps = should_restart_launched_apps(restore_local_proxy or routing_mode == "full")
    messages = []
    if active_connections:
        messages.append(str(active_connections) + " active proxy connection(s) will be closed.")
    if apps and restart_apps:
        messages.append(str(len(apps)) + " launched app(s) will be closed and restarted after reconnect.")
    elif apps:
        if routing_mode == "bridge":
            messages.append(str(len(apps)) + " Bridge-routed app(s) will remain open; their TCP connections stay intercepted but pause while the local proxy is unavailable.")
        elif routing_mode == "full":
            messages.append(str(len(apps)) + " launched app(s) will remain open and may use the normal connection while WARP reconnects.")
        else:
            messages.append(str(len(apps)) + " launched app(s) will remain open and may connect directly while the local proxy is unavailable.")
    return not messages or messagebox.askyesno("Reconnect WARP", "\n\n".join(messages) + "\n\nContinue?")

def reconnect_toggle():
    if routing_mode_busy or warp_command_busy or current_status in ("connecting", "disconnecting"):
        toast("WARP is busy")
        return
    if confirm_reconnect():
        submit(reconnect_action())

def proxy_toggle():
    if routing_mode == "full":
        toast("The local proxy is not used in Full WARP mode")
        return
    if routing_mode_busy or warp_command_busy:
        toast("WARP is busy")
        return
    if proxy_port is not None:
        if confirm_close_connections("Stop proxy"):
            submit(stop_proxy())
    elif current_status == "connected":
        submit(start_proxy(port_value))
    else:
        toast("Connect WARP first")

def proxy_only_toggle():
    if routing_mode_busy or warp_command_busy or current_status in ("connecting", "disconnecting"):
        toast("WARP is busy")
        return
    if not warp_mode:
        toast("Could not read WARP mode")
        return
    enabling = not mode_is_local_proxy(warp_mode)
    if enabling:
        message = ("Switch WARP to Local proxy mode?\n\n"
                   "Only applications configured to use this local proxy will use WARP. "
                   "Firefox and other applications will connect directly.\n\n"
                   "WARP will disconnect and reconnect.")
    else:
        message = ("Switch WARP back to full-tunnel mode?\n\n"
                   "Every application, including Firefox, will be routed through WARP again.\n\n"
                   "WARP will disconnect and reconnect.")
    if not messagebox.askyesno("Proxy-only WARP", message):
        return
    if not confirm_close_connections("Switch WARP mode"):
        return
    submit(proxy_only_action())

def proxy_url():
    return "http://127.0.0.1:" + str(proxy_port) if proxy_port is not None else None

def copy_text(text, what):
    if text:
        root.clipboard_clear()
        root.clipboard_append(text)
        toast(what + " copied")

def copy_url():
    copy_text(proxy_url(), "Proxy URL")

def copy_env():
    url = proxy_url()
    if url:
        copy_text("; ".join('$env:' + key + '="' + url + '"' for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy")), "PowerShell env")

def toast(text):
    global toast_job
    toast_text.set(text)
    if toast_job:
        root.after_cancel(toast_job)
    toast_job = root.after(2200, lambda: toast_text.set(""))

#dialogs
def dark_window(title, size):
    win = tk.Toplevel(root)
    win.title(title)
    try:
        width, height = (int(part) for part in size.lower().split("x"))
        win.geometry(f"{px(width)}x{px(height)}")
    except ValueError:
        win.geometry(size)
    win.configure(bg=BG)
    win.transient(root)
    return win

def open_auto_rotate():
    win = dark_window("Auto Rotate", "500x520")
    win.resizable(False, False)
    enabled = tk.BooleanVar(value=config["auto_rotate_enabled"])
    verify_ip = tk.BooleanVar(value=config["auto_rotate_verify_ip"])
    mode = tk.StringVar(value=config["auto_rotate_connection_mode"])
    tk.Label(win, text="Automatic WARP reconnection", bg=BG, fg=TEXT,
             font=("Segoe UI", 12, "bold")).pack(anchor="w", padx=20, pady=(18, 8))
    ttk.Checkbutton(win, text="Enable Auto Rotate", variable=enabled).pack(anchor="w", padx=20)
    row = tk.Frame(win, bg=BG)
    row.pack(fill="x", padx=20, pady=(14, 8))
    tk.Label(row, text="Interval (seconds)", bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(side="left")
    interval = ttk.Entry(row, width=9, justify="center")
    interval.insert(0, str(config["auto_rotate_interval"]))
    interval.pack(side="right")
    tk.Label(win, text="Connection handling", bg=BG, fg=TEXT, font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=20, pady=(10, 4))
    choices = (("wait", "Wait for idle"), ("close", "Close connected proxy apps"), ("immediate", "Rotate immediately"))
    for value, label in choices:
        ttk.Radiobutton(win, text=label, value=value, variable=mode).pack(anchor="w", padx=24, pady=2)
    description = tk.Label(win, text="", bg=BG, fg=MUTED, font=("Segoe UI", 9), justify="left",
                           wraplength=450, anchor="w")
    description.pack(fill="x", padx=24, pady=(5, 10))

    def update_description(*_):
        descriptions = {
            "wait": "Waits until EWP's local proxy has no active connections. Full WARP device-wide traffic cannot be inspected, so this policy cannot wait for those connections.",
            "close": "Finds processes connected to EWP's local proxy and terminates them with their child process trees. This can close other windows or tabs in the same process. External apps cannot be restarted.",
            "immediate": "Reconnects as soon as the interval expires. Existing connections are interrupted, but applications are not deliberately terminated."
        }
        description.config(text=descriptions[mode.get()])
    mode.trace_add("write", update_description)
    update_description()
    ttk.Checkbutton(win, text="Check public IP after rotation", variable=verify_ip).pack(anchor="w", padx=20, pady=(3, 5))
    tk.Label(win, textvariable=auto_rotate_status, bg=BG, fg=GREEN, font=("Segoe UI", 9)).pack(anchor="w", padx=20, pady=(8, 2))
    tk.Label(win, text="Auto Rotate is off by default. Settings are saved for the next launch. "
             "Cloudflare does not guarantee a different IP after reconnecting.",
             bg=BG, fg=FAINT, font=("Segoe UI", 8), justify="left", wraplength=450).pack(anchor="w", padx=20, pady=(4, 10))
    hint = tk.Label(win, text="", bg=BG, fg=RED, font=("Segoe UI", 9))
    hint.pack(anchor="w", padx=20)

    def save_auto_rotate():
        try:
            seconds = int(interval.get().strip())
            if not 60 <= seconds <= 86400:
                raise ValueError()
        except ValueError:
            hint.config(text="Interval must be 60–86400 seconds")
            return
        if enabled.get() and mode.get() == "close" and not (config["auto_rotate_enabled"] and config["auto_rotate_connection_mode"] == "close"):
            if not messagebox.askyesno("Close connected proxy apps",
                                       "Auto Rotate will force-terminate processes connected to EWP's local proxy, including their child processes. "
                                       "Other windows or tabs in those processes may close, and unsaved work may be lost. Continue?"):
                return
        config["auto_rotate_enabled"] = enabled.get()
        config["auto_rotate_interval"] = seconds
        config["auto_rotate_connection_mode"] = mode.get()
        config["auto_rotate_verify_ip"] = verify_ip.get()
        save_settings()
        submit(configure_auto_rotate_runtime(reset=True))
        toast("Auto Rotate enabled" if enabled.get() else "Auto Rotate disabled")
        win.destroy()

    buttons = tk.Frame(win, bg=BG)
    buttons.pack(fill="x", padx=20, pady=(8, 16))
    ttk.Button(buttons, text="Save", style="Accent.TButton", command=save_auto_rotate).pack(side="right")
    ttk.Button(buttons, text="Cancel", command=win.destroy).pack(side="right", padx=(0, 8))
    interval.focus_set()


def open_port_dialog():
    if proxy_port is not None:
        toast("Stop the proxy to change the port")
        return
    win = dark_window("Port", "300x170")
    win.resizable(False, False)
    tk.Label(win, text="Local proxy port", bg=BG, fg=TEXT, font=("Segoe UI", 11, "bold")).pack(pady=(22, 2))
    tk.Label(win, text="127.0.0.1 only", bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack()
    entry = ttk.Entry(win, width=8, font=("Consolas", 13), justify="center")
    entry.insert(0, str(port_value))
    entry.pack(pady=12, ipady=3)
    entry.focus_set(); entry.select_range(0, "end")
    hint = tk.Label(win, text="", bg=BG, fg=RED, font=("Segoe UI", 9))
    hint.pack()

    def save_port(_event=None):
        global port_value
        try:
            value = int(entry.get().strip())
            if not 1 <= value <= 65535:
                raise ValueError()
        except ValueError:
            hint.config(text="Port must be 1\u201365535")
            return
        port_value = value
        save_settings()
        apply_state()
        win.destroy()

    entry.bind("<Return>", save_port)
    win.bind("<Escape>", lambda e: win.destroy())
    win.grab_set()

def open_launcher():
    descriptions = {
        "proxy": "Sets HTTP_PROXY and HTTPS_PROXY for the launched child process. Apps can ignore these settings.",
        "full": "Launches the app normally. The full WARP tunnel routes all device traffic, not only this app.",
        "bridge": "ProxyBridge transparently routes this executable's TCP traffic. UDP/DNS may go direct, and other instances with the same executable name also match. Select a direct .exe, not a .cmd or shell command.",
    }
    if routing_mode_busy:
        toast("Routing mode is changing")
        return
    win = dark_window("Launch app", "560x220" if routing_mode == "bridge" else "560x190")
    win.resizable(True, False)
    tk.Label(win, text="Launch an app - " + routing_mode_label(routing_mode), bg=BG, fg=TEXT, font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=20, pady=(18, 2))
    tk.Label(win, text=descriptions[routing_mode], bg=BG, fg=MUTED, font=("Segoe UI", 9),
             wraplength=520, justify="left").pack(anchor="w", padx=20)
    row = tk.Frame(win, bg=BG)
    row.pack(fill="x", padx=20, pady=14)
    box = ttk.Combobox(row, font=("Consolas", 10), values=command_history)
    box.set(command_history[0] if command_history else config["command"])
    box.pack(side="left", fill="x", expand=True, ipady=6)
    box.focus_set()

    def browse():
        filters = [("Windows executable", "*.exe")] if routing_mode == "bridge" else [("Programs", "*.exe *.bat *.cmd"), ("All files", "*.*")]
        path = filedialog.askopenfilename(parent=win, title="Choose an application", filetypes=filters)
        if path:
            box.set('"' + path + '"' if " " in path else path)

    def go(_event=None):
        if not box.get().strip():
            return
        submit(launch_app(box.get()))
        win.destroy()

    ttk.Button(row, text="Browse\u2026", command=browse).pack(side="left", padx=(8, 0))
    ttk.Button(win, text="Launch  \u2192", style="Accent.TButton", command=go).pack(anchor="e", padx=20)
    box.bind("<Return>", go)
    win.bind("<Escape>", lambda e: win.destroy())

def open_about():
    messagebox.showinfo("About & limits", (
        f"Espress0's WARP Proxy  v{APP_VERSION}\n\n"
        "Proxy mode sets proxy environment variables for apps launched by EWP. Apps can ignore them.\n\n"
        "Full WARP mode tunnels device traffic when WARP is in a full-tunnel mode.\n\n"
        "ProxyBridge mode uses the installed ProxyBridge service to intercept TCP connections by executable name. "
        "Rules are not PID-specific, so other processes with the same executable name also match. UDP may go direct "
        "when the upstream is HTTP.\n\n"
        "Not a kill switch: WARP or the local proxy can fail between status checks.\n\n"
        "'Connected' or an IP check does not prove a destination or DNS lookup uses WARP.\n\n"
        "Reconnecting does not guarantee a different egress IP.\n\n"
        "The local proxy is unauthenticated on localhost; other local programs can use it."))

#diagnostics window + log rendering
def classify(message):
    if "\n" in message:
        return "info" #multi-line blocks (CLI help) stay neutral
    low = message.lower()
    if any(k in low for k in ("failed", "error", "cannot", "could not", "exited")):
        return "error"
    if "launched process" in low or "proxy started" in low:
        return "ok"
    if any(k in low for k in ("disconnect", "stopping", "does not prove", "unknown", "not connected")):
        return "warn"
    if "connected" in low:
        return "ok"
    return "info"

def log_visible(level):
    mode = log_filter.get()
    return mode == "all" or (mode == "warn" and level in ("warn", "error")) or (mode == "error" and level == "error")

def write_entry(stamp, text, level):
    at_bottom = output.yview()[1] >= 0.999
    output.config(state="normal")
    output.insert("end", stamp + " ", "ts")
    output.insert("end", text + "\n", level)
    output.config(state="disabled")
    if at_bottom:
        output.see("end")

def append_log(message):
    #message looks like "[HH:MM:SS] text"; the CLI help is multi-line, so keep the rest intact
    stamp, _, text = message.partition("] ")
    level = classify(text)
    log_entries.append((stamp + "]", text, level))
    if len(log_entries) > 2000:
        del log_entries[:200]
        render_log()
    elif output is not None and log_visible(level):
        write_entry(stamp + "]", text, level)

def render_log():
    if output is None:
        return
    output.config(state="normal")
    output.delete("1.0", "end")
    output.config(state="disabled")
    for stamp, text, level in log_entries:
        if log_visible(level):
            write_entry(stamp, text, level)
    output.see("end")

def clear_log(_event=None):
    log_entries.clear()
    render_log()

def copy_log():
    copy_text("\n".join(s + " " + t for s, t, lvl in log_entries if log_visible(lvl)), "Log")

def open_log_file():
    try:
        if LOG_PATH.is_file():
            os.startfile(str(LOG_PATH))
        else:
            toast("No log file yet")
    except (OSError, AttributeError) as error:
        log("Could not open log file: " + str(error))
        toast("Could not open log file")

def open_diagnostics():
    global diag_win, output
    if diag_win is not None and diag_win.winfo_exists():
        diag_win.lift(); diag_win.focus_set()
        return
    diag_win = win = dark_window("Diagnostics", "760x460")
    win.minsize(520, 300)
    bar = tk.Frame(win, bg=BG)
    bar.pack(fill="x", padx=16, pady=(14, 8))
    tk.Label(bar, text="Diagnostics", bg=BG, fg=TEXT, font=("Segoe UI", 12, "bold")).pack(side="left")
    ttk.Button(bar, text="Copy", command=copy_log, width=6).pack(side="right")
    ttk.Button(bar, text="Clear", command=clear_log, width=6).pack(side="right", padx=(0, 6))
    ttk.Button(bar, text="Log file", command=open_log_file, width=8).pack(side="right", padx=(0, 6))
    for value, text in (("error", "Errors"), ("warn", "Warnings+"), ("all", "All")):
        ttk.Radiobutton(bar, text=text, value=value, variable=log_filter, command=render_log).pack(side="right", padx=(0, 6))
    box = tk.Frame(win, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
    box.pack(fill="both", expand=True, padx=16, pady=(0, 16))
    scrollbar = ttk.Scrollbar(box)
    scrollbar.pack(side="right", fill="y")
    output = tk.Text(box, state="disabled", wrap="word", bg="#0d1312", fg="#b7cdc3", relief="flat", borderwidth=0,
                     padx=12, pady=10, font=("Consolas", 9), yscrollcommand=scrollbar.set, spacing1=1, spacing3=1)
    output.pack(fill="both", expand=True)
    scrollbar.config(command=output.yview)
    output.tag_config("ts", foreground=FAINT)
    output.tag_config("info", foreground="#b7cdc3")
    output.tag_config("ok", foreground=GREEN)
    output.tag_config("warn", foreground=AMBER)
    output.tag_config("error", foreground=RED)
    win.bind("<Control-l>", clear_log)

    def closed():
        global output
        output = None
        win.destroy()

    win.protocol("WM_DELETE_WINDOW", closed)
    render_log()

#state -> UI
def fmt_uptime(seconds):
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"

def apply_state():
    running = proxy_port is not None
    connected = current_status == "connected"
    busy = routing_mode_busy or warp_command_busy or current_status in ("connecting", "disconnecting")
    main_switch.set("busy" if busy else "on" if connected else "off")
    text, color = {
        "connected": ("Connected", TEXT), "connecting": ("Connecting\u2026", AMBER),
        "disconnecting": ("Disconnecting\u2026", AMBER), "disconnected": ("Disconnected", MUTED),
        "error": ("WARP error", RED),
    }.get(current_status, ("Status unknown", AMBER))
    if busy and current_status in ("connected", "disconnected", "unknown", "error"):
        text, color = "Working\u2026", AMBER
    status_label.config(text=text, fg=color)
    if warp.path is None and cli_lock is not None:
        info1.config(text="warp-cli not found")
        info1.pack(before=info2)
    else:
        info1.pack_forget()
    if not running:
        info2.config(text="")
    if routing_mode == "bridge":
        if warp_mode and connected and mode_is_local_proxy(warp_mode) and running:
            if bridge.connected:
                text, color = ("ProxyBridge \u2022 executable TCP is intercepted; UDP/DNS may go direct", GREEN)
            else:
                text, color = ("ProxyBridge \u2022 local proxy ready; service connects when an app launches", MUTED)
        else:
            text, color = ("ProxyBridge \u2022 requires WARP Local proxy and EWP proxy", AMBER)
    elif routing_mode == "full":
        if warp_mode and connected and mode_routes_traffic(warp_mode) is True:
            text, color = ("Full WARP \u2022 all device traffic uses WARP", GREEN)
        else:
            text, color = ("Full WARP \u2022 full-tunnel mode required", AMBER)
    elif warp_mode and connected and mode_is_local_proxy(warp_mode):
        if not proxy.upstream:
            text, color = ("Local proxy mode \u2022 no SOCKS5 upstream", AMBER)
        elif running:
            text, color = ("Proxy \u2022 selected apps use WARP", GREEN)
        else:
            text, color = ("Proxy \u2022 local proxy off", MUTED)
    elif warp_mode and connected and mode_routes_traffic(warp_mode) is True:
        text, color = (("All apps use WARP \u2022 SOCKS5 may fail", AMBER) if proxy.upstream
                       else ("All apps use WARP (Firefox too)", AMBER))
    elif warp_mode and connected and mode_routes_traffic(warp_mode) is False:
        text, color = (describe_mode(warp_mode) + " \u2022 traffic not tunnelled", AMBER)
    else:
        text, color = ("", AMBER)
    info3.config(text=text, fg=color)
    proxy_switch.set("on" if running else "off", dim=routing_mode == "full" or (not connected and not running))
    card.itemconfig(card_sub, text="Not used in Full WARP mode" if routing_mode == "full"
                    else ("Listening on 127.0.0.1:" + str(proxy_port)) if running
                    else "Off" if connected else "Needs WARP connected",
                    fill=GREEN if running else MUTED)

def update_ui():
    global current_status, proxy_port, proxy_since, active_connections, warp_command_busy, warp_mode, routing_mode, tick, auto_rotate_display
    changed = False
    try:
        while True:
            kind, value = events.get_nowait()
            if kind == "status":
                current_status = value; changed = True
            elif kind == "warp_busy":
                warp_command_busy = value; changed = True
            elif kind == "proxy":
                proxy_port = value
                proxy_since = time.monotonic() if value is not None else None
                if value is None:
                    active_connections = 0
                changed = True
            elif kind == "metrics":
                active_connections = value
            elif kind == "history":
                if value:
                    if value in command_history:
                        command_history.remove(value)
                    command_history.insert(0, value)
                    del command_history[10:]
            elif kind == "ips":
                ip_error_text.set("")
                ipv4_text.set(value["ipv4"] or "Unavailable")
                ipv6_text.set(value["ipv6"] or "Unavailable")
                prefix_text.set(value["prefix"] or "Unavailable")
                adapter_text.set(value["adapter"])
                path_text.set(value["path"])
                checked_text.set(value["time"] or "No successful check")
                comparison_text.set(value["comparison"])
            elif kind == "ips_clear":
                ip_error_text.set("")
                for var in (ipv4_text, ipv6_text, prefix_text, adapter_text, path_text):
                    var.set("Not connected")
                comparison_text.set("Waiting for a new connection")
            elif kind == "auto_rotate":
                state, remaining = value
                if state in ("Waiting", "Paused - WARP disconnected", "Retrying") and remaining is not None:
                    auto_rotate_display = state + " " + fmt_uptime(remaining)
                elif state == "Waiting for idle" and remaining is not None:
                    auto_rotate_display = state + " (" + str(remaining) + " active)"
                else:
                    auto_rotate_display = state
                auto_rotate_status.set(auto_rotate_display)
            elif kind == "mode":
                warp_mode = value
                mode_text.set((describe_mode(value) + " (" + value + ")") if value else "Unknown")
                changed = True
            elif kind == "ip_error":
                for var in (ipv4_text, ipv6_text, prefix_text, adapter_text, path_text):
                    var.set("Unavailable")
                comparison_text.set("\u2014")
                if warp_mode and mode_routes_traffic(warp_mode) is False and not (proxy.upstream and mode_is_local_proxy(warp_mode)):
                    value = ("WARP is in " + describe_mode(warp_mode) + " mode, which has no tunnel adapter to inspect. "
                             "Traffic is only routed through WARP in Traffic and DNS or Traffic only mode.")
                ip_error_text.set(value)
            elif kind == "ip_busy":
                set_ip_busy(value)
            elif kind == "update":
                tag, url = value
                if messagebox.askyesno("Update available",
                                       f"Espress0's WARP Proxy {tag} is available (you have v{APP_VERSION}).\n\nOpen the release page?"):
                    webbrowser.open(url)
            elif kind == "routing_mode":
                routing_mode = value
                changed = True
            elif kind == "bridge_install_prompt":
                approved = messagebox.askyesno(
                    "Install ProxyBridge",
                    "ProxyBridge is not installed.\n\n"
                    "Download and install the official ProxyBridge 4.4.0 Windows release?\n\n"
                    "The installer will be downloaded from the official GitHub release and SHA-256 verified. "
                    "Windows will request administrator approval (UAC). EWP itself will not run as administrator."
                )
                if not value.done():
                    value.set_result(approved)
            elif kind == "bridge_install_complete":
                messagebox.showinfo(
                    "ProxyBridge installed",
                    "Installation finished. If ProxyBridge opened, exit it completely, including from the system tray. "
                    "Click OK when it is closed so EWP can connect to its service."
                )
                if not value.done():
                    value.set_result(True)
            elif kind == "toast":
                toast(value)
            elif kind == "log":
                append_log(value)
    except queue.Empty:
        pass
    if changed:
        apply_state()
    tick += 1
    if proxy_port is not None and tick % 5 == 0:
        info2.config(text=f"{active_connections} active  \u2022  {fmt_uptime(time.monotonic() - proxy_since)}")
    root.after(100, update_ui)

def close_app():
    if not confirm_close_connections("Quit"):
        return

    async def cleanup():
        try:
            if auto_rotate_scheduler is not None:
                auto_rotate_scheduler.stop()
                if auto_rotate_scheduler.task is not None and not auto_rotate_scheduler.task.done():
                    await auto_rotate_scheduler.task
            await close_launched(force=routing_mode == "bridge")
        except Exception as error:
            log("EWP will remain open because a launched process could not be closed: " + str(error))
            events.put(("toast", "Could not close all launched apps; EWP remains active"))
            return False
        await asyncio.to_thread(bridge.close)
        await proxy.stop()
        current = asyncio.current_task()
        tasks = [task for task in asyncio.all_tasks() if task != current]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        return True

    future = submit(cleanup())

    def finish():
        if not future.done():
            root.after(100, finish)
            return
        try:
            if future.result() is False:
                return
        except Exception as error:
            log("EWP could not finish cleanup and will remain open: " + str(error))
            toast("Cleanup failed - see diagnostics")
            return
        loop.call_soon_threadsafe(loop.stop)
        root.destroy()

    finish()
#Windows otherwise groups this window under the Python executable icon
if sys.platform == "win32":
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("espress0.warpproxy.launcher")
    except (OSError, AttributeError) as error:
        log("Could not set Windows taskbar identity: " + str(error))

#main window
root = tk.Tk()
root.report_callback_exception = log_uncaught
loop.set_exception_handler(lambda l, ctx: logger.error("Async task failed: %s", ctx.get("message"), exc_info=ctx.get("exception")))
try:
    SCALE = max(1.0, root.winfo_fpixels("1i") / 96.0)
except tk.TclError:
    SCALE = 1.0
root.tk.call("tk", "scaling", (96.0 * SCALE) / 72.0) #font sizes stay proportional
logger.info("UI scale: %.2f", SCALE)
base_dir = Path(__file__).resolve().parent
root.tk.call("source", str(base_dir / "vendor" / "azure" / "azure.tcl"))
root.tk.call("set_theme", "dark")
ttk.Style(root).configure("Accent.TButton", foreground="#09231a")
icon_image = tk.PhotoImage(file=str(base_dir / "assets" / "icon.png"))
root.iconphoto(True, icon_image)
if sys.platform == "win32":
    try:
        root.iconbitmap(str(base_dir / "assets" / "icon.ico"))
    except tk.TclError as error:
        log("Could not set Windows icon: " + str(error))
root.title("WARP Proxy")
root.geometry(f"{px(380)}x{px(640)}")
root.resizable(False, False)
root.configure(bg=BG)
toast_text = tk.StringVar(value="")
log_filter = tk.StringVar(value="all")
ipv4_text = tk.StringVar(value="Not checked")
ipv6_text = tk.StringVar(value="Not checked")
prefix_text = tk.StringVar(value="Not checked")
adapter_text = tk.StringVar(value="Not checked")
path_text = tk.StringVar(value="Not checked")
checked_text = tk.StringVar(value="Never")
comparison_text = tk.StringVar(value="No prior connection to compare")
ip_error_text = tk.StringVar(value="")
mode_text = tk.StringVar(value="Not read yet")
auto_rotate_status = tk.StringVar(value=auto_rotate_display)

frame = tk.Frame(root, bg=BG, padx=20, pady=14)
frame.pack(fill="both", expand=True)

#top bar: menu (right), like a profile picker
top = tk.Frame(frame, bg=BG)
top.pack(fill="x")
top.columnconfigure(0, weight=1, uniform="top")
top.columnconfigure(1, weight=0)
top.columnconfigure(2, weight=1, uniform="top")
menu_button = tk.Label(top, text="\u22ee", bg=BG, fg=TEXT, font=("Segoe UI", 16, "bold"), cursor="hand2",
                       padx=px(8), takefocus=True, highlightthickness=2, highlightbackground=BG, highlightcolor=GREEN)
menu_button.grid(row=0, column=2, sticky="e")

#custom popup menu: the native Windows menu can't be themed (white border, square corners)
MENU_KEY = "#010203" #transparent colour on Windows; harmless near-black elsewhere
menu_win = None
menu_click_id = None

def close_menu(_event=None):
    global menu_win, menu_click_id
    if menu_click_id is not None:
        root.unbind("<Button-1>", menu_click_id)
        menu_click_id = None
    if menu_win is not None:
        try:
            menu_win.destroy()
        except tk.TclError:
            pass
        menu_win = None

def show_menu(_event=None):
    global menu_win, menu_click_id
    if menu_win is not None:
        close_menu()
        return
    running = proxy_port is not None
    warp_ready = warp.path is not None and not routing_mode_busy and not warp_command_busy and current_status not in ("connecting", "disconnecting")
    items = [("Launch app\u2026", open_launcher, running or (routing_mode == "full" and current_status == "connected")),
             ("Auto Rotate: " + ("On" if config["auto_rotate_enabled"] else "Off"), open_auto_rotate, True),
             ("Routing mode: " + routing_mode_label(routing_mode), open_routing_mode, warp_ready),
             ("Copy proxy URL", copy_url, running),
             ("Port: " + str(port_value) + "\u2026", open_port_dialog, True),
             ("Copy PowerShell env", copy_env, running),
             ("Close apps with proxy: " + ("On" if close_launched_apps else "Off"), toggle_close_launched, True),
             ("Reconnect apps: " + reconnect_apps_label(), toggle_reconnect_apps, True), None,
             ("WARP IP details", lambda: open_window(ip_win), True), ("Reconnect & check IP", reconnect_toggle, warp_ready),
             ("Diagnostics", open_diagnostics, True), ("Check for updates", lambda: submit(update_check()), True),
             ("About & limits", open_about, True), None, ("Quit", close_app, True)]
    width, row, sep, pad = px(252), px(34), px(11), px(8)
    height = pad * 2 + sum(sep if item is None else row for item in items)
    win = menu_win = tk.Toplevel(root)
    win.overrideredirect(True)
    win.configure(bg=MENU_KEY)
    try:
        win.attributes("-topmost", True)
        win.attributes("-transparentcolor", MENU_KEY) #Windows: gives true rounded corners
    except tk.TclError:
        pass
    x = menu_button.winfo_rootx() + menu_button.winfo_width() - width
    y = menu_button.winfo_rooty() + menu_button.winfo_height() + px(4)
    win.geometry(f"{width}x{height}+{max(0, x)}+{y}")
    canvas = tk.Canvas(win, width=width, height=height, bg=MENU_KEY, highlightthickness=0, borderwidth=0)
    canvas.pack()
    canvas.create_image(0, 0, image=rounded_image(width, height, px(14), CARD, MENU_KEY, BORDER), anchor="nw")
    hover_image = rounded_image(width - px(16), row - px(4), px(9), "#243532", CARD)
    hover = canvas.create_image(px(8), 0, image=hover_image, anchor="nw", state="hidden")
    rows, top_y = [], pad
    for item in items:
        if item is None:
            canvas.create_line(px(18), top_y + sep // 2, width - px(18), top_y + sep // 2, fill=BORDER)
            top_y += sep
            continue
        label_text, command, enabled = item
        canvas.create_text(px(22), top_y + row // 2, text=label_text, anchor="w", font=("Segoe UI", 10),
                           fill=TEXT if enabled else FAINT)
        rows.append((top_y, top_y + row, command, enabled))
        top_y += row

    enabled_rows = [r for r in rows if r[3]]
    selected = {"index": None}

    def select(index):
        if not enabled_rows:
            return
        index %= len(enabled_rows)
        selected["index"] = index
        canvas.coords(hover, px(8), enabled_rows[index][0] + px(2))
        canvas.itemconfigure(hover, state="normal")

    def move(delta):
        base = selected["index"]
        select(0 if base is None else base + delta)

    def activate(_event=None):
        if selected["index"] is not None:
            row = enabled_rows[selected["index"]]
            close_menu()
            root.after(10, row[2])

    def row_at(event):
        return next((r for r in rows if r[0] <= event.y < r[1]), None)

    def motion(event):
        hit = row_at(event)
        if hit and hit[3]:
            canvas.coords(hover, px(8), hit[0] + px(2))
            canvas.itemconfigure(hover, state="normal")
            selected["index"] = enabled_rows.index(hit)
        else:
            canvas.itemconfigure(hover, state="hidden")
            selected["index"] = None

    def click(event):
        hit = row_at(event)
        if hit and hit[3]:
            close_menu()
            root.after(10, hit[2])

    canvas.bind("<Motion>", motion)
    canvas.bind("<Leave>", lambda e: canvas.itemconfigure(hover, state="hidden"))
    canvas.bind("<Button-1>", click)
    win.bind("<Escape>", close_menu)
    win.bind("<Up>", lambda e: (move(-1), "break")[1])
    win.bind("<Down>", lambda e: (move(1), "break")[1])
    win.bind("<Return>", activate)
    win.bind("<space>", activate)
    win.bind("<FocusOut>", lambda e: root.after(80, close_menu) if menu_win is win else None)
    menu_click_id = root.bind("<Button-1>", lambda e: None if e.widget is menu_button else close_menu(), add="+")
    win.focus_force()

menu_button.bind("<Button-1>", show_menu)
menu_button.bind("<Return>", show_menu)
menu_button.bind("<space>", show_menu)
menu_button.bind("<FocusIn>", lambda e: menu_button.configure(highlightbackground=GREEN))
menu_button.bind("<FocusOut>", lambda e: menu_button.configure(highlightbackground=BG))

#centre: logo, big toggle, status
center = tk.Frame(frame, bg=BG)
center.pack(expand=True)
sub = max(1, icon_image.width() // px(110))
logo = icon_image.subsample(sub, sub)
tk.Label(center, image=logo, bg=BG, borderwidth=0).pack()
tk.Label(center, text="WARP Proxy", bg=BG, fg=TEXT, font=("Segoe UI", 22, "bold")).pack(pady=(px(10), px(22)))
main_switch = Switch(center, 100, 54, BG, warp_toggle)
main_switch.pack()
status_label = tk.Label(center, text="Checking\u2026", bg=BG, fg=AMBER, font=("Segoe UI", 12, "bold"))
status_label.pack(pady=(px(14), px(4)))
info1 = tk.Label(center, text="", bg=BG, fg=MUTED, font=("Consolas", 10))
info1.pack()
info2 = tk.Label(center, text="", bg=BG, fg=FAINT, font=("Consolas", 10))
info2.pack(pady=(2, 0))
info3 = tk.Label(center, text="", bg=BG, fg=AMBER, font=("Segoe UI", 9))
info3.pack(pady=(8, 0))

#toast line
tk.Label(frame, textvariable=toast_text, bg=BG, fg=GREEN, font=("Segoe UI", 9, "bold"), height=1).pack(pady=(0, 6))

#bottom card: local proxy (background drawn as an anti-aliased image)
card = tk.Canvas(frame, width=px(340), height=px(76), bg=BG, highlightthickness=0, borderwidth=0, cursor="hand2")
card.pack(pady=(0, px(6)))
card_bg = rounded_image(px(340), px(76), px(16), CARD, BG, BORDER)
card_icon = rounded_image(px(44), px(44), px(11), BORDER, CARD)
card.create_image(0, 0, image=card_bg, anchor="nw")
card.create_image(px(14), px(16), image=card_icon, anchor="nw")
card.create_text(px(36), px(38), text="\u21c4", fill=MUTED, font=("Segoe UI", 16))
card.create_text(px(74), px(28), text="Local proxy", anchor="w", fill=TEXT, font=("Segoe UI", 11, "bold"))
card_sub = card.create_text(px(74), px(50), text="", anchor="w", fill=MUTED, font=("Segoe UI", 9))
proxy_switch = Switch(card, 52, 30, CARD, proxy_toggle)
card.create_window(px(298), px(38), window=proxy_switch)
card.bind("<Button-1>", lambda e: proxy_toggle())

#WARP IP details window: built once so values keep updating while it is hidden
def open_window(win):
    win.deiconify()
    win.lift()
    win.focus_set()

ip_win = tk.Toplevel(root)
ip_win.title("WARP IP details")
ip_win.geometry(f"{px(580)}x{px(360)}")
ip_win.minsize(px(480), px(340))
ip_win.configure(bg=BG)
ip_win.withdraw()
ip_win.protocol("WM_DELETE_WINDOW", ip_win.withdraw)
ip_inner = tk.Frame(ip_win, bg=BG, padx=20, pady=16)
ip_inner.pack(fill="both", expand=True)
ip_head = tk.Frame(ip_inner, bg=BG)
ip_head.pack(fill="x", pady=(0, 12))
tk.Label(ip_head, text="WARP IP details", bg=BG, fg=TEXT, font=("Segoe UI", 13, "bold")).pack(side="left")
refresh_ip_button = ttk.Button(ip_head, text="Check IPs", style="Accent.TButton", command=refresh_button, width=11)
refresh_ip_button.pack(side="right")
reconnect_ip_button = ttk.Button(ip_head, text="Reconnect & check", command=reconnect_toggle, width=17)
reconnect_ip_button.pack(side="right", padx=(0, 8))
spinner_blank = tk.PhotoImage(width=px(26), height=px(26))
ip_spinner = tk.Label(ip_head, image=spinner_blank, bg=BG, borderwidth=0)
ip_spinner.pack(side="right", padx=(0, 12))
ip_grid = tk.Frame(ip_inner, bg=BG)
ip_grid.pack(fill="x")
ip_grid.columnconfigure(1, weight=1)
for row, (title, variable) in enumerate((("WARP mode", mode_text), ("Check path", path_text), ("Public IPv4", ipv4_text), ("Public IPv6", ipv6_text),
                                         ("Public IPv6 /64", prefix_text), ("WARP adapter IPv6", adapter_text),
                                         ("Last successful", checked_text), ("After reconnect", comparison_text))):
    tk.Label(ip_grid, text=title, bg=BG, fg=MUTED, font=("Segoe UI", 9)).grid(row=row, column=0, sticky="nw", padx=(0, px(14)), pady=px(3))
    tk.Label(ip_grid, textvariable=variable, bg=BG, fg=TEXT, font=("Segoe UI", 9), anchor="w", justify="left",
             wraplength=px(365)).grid(row=row, column=1, sticky="ew", pady=px(3))
tk.Label(ip_inner, textvariable=ip_error_text, bg=BG, fg=RED, font=("Segoe UI", 9), justify="left", anchor="w", wraplength=px(500)).pack(anchor="w", pady=(px(10), 0))
tk.Label(ip_inner, text="IP checks do not prove WARP routing.", bg=BG, fg=AMBER, font=("Segoe UI", 9)).pack(anchor="w", pady=(12, 0))

root.bind("<Control-d>", lambda e: open_diagnostics())
root.bind("<Control-q>", lambda e: close_app())
root.bind("<F10>", show_menu)
apply_state()
print_banner() #also works when the launcher starts from a terminal
threading.Thread(target=loop.run_forever, daemon=True).start()
root.protocol("WM_DELETE_WINDOW", close_app)
root.after(100, update_ui)
submit(initialize())
log("Settings file: " + str(CONFIG_PATH))
if config_error:
    log("Configuration error; using defaults: " + config_error)
log("WARP status does not prove routing. No OS kill switch is installed.")
root.mainloop()
