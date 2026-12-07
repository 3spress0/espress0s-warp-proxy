#imports
import asyncio
import concurrent.futures
import queue
import socket
import sys
from datetime import datetime
from pathlib import Path
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import customtkinter as ctk

from banner import print_banner
from config import load
from launcher import launch
from connection_monitor import check_and_stop
from ip_diagnostics import warp_adapter, fetch_ip, ipv6_prefix, compare_addresses
from proxy import LocalProxy
from warp import Warp

#vars
try:
    config = load()
    config_error = None
except (ValueError, OSError) as error:
    config = {"port": 8080, "poll_seconds": 2, "command": ""}
    config_error = str(error)

events = queue.Queue()
loop = asyncio.new_event_loop()
warp = Warp()
warp_status = "unknown"
last_status_error = None
cli_lock = None
operation_lock = None
ip_lock = None
connection_epoch = 0
session_ips = {"ipv4": None, "ipv6": None}
previous_ips = None
ip_pending = False
last_ip_success = None
current_status = "unknown"
proxy_port = None
proxy_since = None
active_connections = 0
command_history = []
log_entries = []

#functions
def log(text):
    message = "[" + datetime.now().strftime("%H:%M:%S") + "] " + str(text)
    events.put(("log", message))
    if sys.stdout is not None:
        try:
            print(message, flush=True)
        except (OSError, UnicodeError, ValueError):
            pass #no console, no problem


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

async def check_warp():
    global warp_status, last_status_error, connection_epoch, previous_ips, session_ips
    if cli_lock is None:
        return False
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
            asyncio.create_task(refresh_ips())
    return status == "connected"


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
            adapter = await asyncio.to_thread(warp_adapter)
            if not await check_warp() or epoch != connection_epoch:
                raise RuntimeError("WARP changed while inspecting the adapter")
            tasks = [asyncio.to_thread(fetch_ip, socket.AF_INET, adapter["index"]),
                     asyncio.to_thread(fetch_ip, socket.AF_INET6, adapter["index"])]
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
                                "adapter": ", ".join(adapter["ipv6"]) or "Unavailable",
                                "time": last_check, "comparison": comparison}))
            log("IP check finished on adapter " + str(adapter["name"]) + ".")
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


proxy = LocalProxy(check_warp, log)

async def initialize():
    global cli_lock, operation_lock, ip_lock
    cli_lock = asyncio.Lock()
    operation_lock = asyncio.Lock()
    ip_lock = asyncio.Lock()
    try:
        commands = await asyncio.to_thread(warp.discover)
        log("CLI: " + str(warp.path))
        log("Discovered commands: " + (", ".join(sorted(commands)) or "(none)"))
        log("CLI help:\n" + warp.discovery)
    except Exception as error:
        log("CLI discovery failed: " + str(error))

    while True:
        await check_and_stop(check_warp, proxy, stop_proxy, log)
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
            await check_warp()
        finally:
            events.put(("warp_busy", False))


def warp_toggle():
    if warp_status in ("connecting", "disconnecting"):
        log("WARP is transitioning; wait before issuing another command")
        return
    if warp_status == "connected" and active_connections:
        if not messagebox.askyesno("Disconnect WARP", "Active proxy connections will be closed. Continue?"):
            update_controls()
            return
    submit(warp_action("disconnect" if warp_status == "connected" else "connect"))


def proxy_toggle():
    if proxy_port is not None:
        if active_connections and not messagebox.askyesno("Stop proxy", "Active proxy connections will be closed. Continue?"):
            update_controls()
            return
        submit(stop_proxy())
    else:
        start_button()

def start_button():
    try:
        port = int(port_text.get())
        if not 1 <= port <= 65535:
            raise ValueError()
    except ValueError:
        messagebox.showerror("Invalid port", "Choose a port between 1 and 65535.")
        return
    submit(start_proxy(port))

async def start_proxy(port):
    try:
        host, actual_port = await proxy.start("127.0.0.1", port)
        events.put(("proxy", actual_port))
        log("Proxy started at http://" + host + ":" + str(actual_port))
    except Exception as error:
        log("Could not start proxy: " + str(error))

async def stop_proxy():
    was_running = proxy.server is not None
    await proxy.stop()
    events.put(("proxy", None))
    if was_running:
        log("Proxy stopped")

def launch_button(_event=None):
    if proxy_port is not None:
        submit(launch_app(command_entry.get()))


def browse_button():
    path = filedialog.askopenfilename(title="Choose an application", filetypes=[("Executables", "*.exe"), ("All files", "*.*")])
    if path:
        command_entry.set('"' + path + '"' if " " in path else path)


def copy_text(text):
    root.clipboard_clear()
    root.clipboard_append(text)
    toast_text.set("Copied to clipboard")
    root.after(2500, lambda: toast_text.set(""))


def copy_url():
    if proxy_port is not None:
        copy_text("http://127.0.0.1:" + str(proxy_port))


def copy_env():
    if proxy_port is not None:
        url = "http://127.0.0.1:" + str(proxy_port)
        copy_text("; ".join('$env:' + key + '="' + url + '"' for key in
                            ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy")))


async def launch_app(command):
    if not proxy.server or not await check_warp():
        log("Cannot launch: proxy is stopped or WARP is not connected.")
        return
    if not proxy.server: #could have stopped while checking WARP
        log("Cannot launch: proxy stopped during status check.")
        return
    port = proxy.server.sockets[0].getsockname()[1]
    try:
        process = launch(command, port)
        log("Launched process " + str(process.pid) + " with proxy environment. Apps can ignore it.")
        events.put(("history", command.strip()))
    except Exception as error:
        log("Launch failed: " + str(error))

def classify(message):
    if "\n" in message: return "info"
    low = message.lower()
    if any(word in low for word in ("failed", "error", "cannot", "could not")): return "error"
    if any(word in low for word in ("disconnect", "stopping", "not connected", "unknown")): return "warn"
    if any(word in low for word in ("connected", "proxy started", "launched process")): return "ok"
    return "info"


def visible(level):
    return log_filter.get() == "all" or (log_filter.get() == "warn" and level in ("warn", "error")) or (log_filter.get() == "error" and level == "error")


def write_log(message, level):
    at_bottom = output.yview()[1] >= 0.999
    output.config(state="normal")
    output.insert("end", message + "\n", level)
    output.config(state="disabled")
    if autoscroll.get() or at_bottom: output.see("end")


def append_log(message):
    level = classify(message)
    log_entries.append((message, level))
    if len(log_entries) > 2000:
        del log_entries[:200]
        render_log()
    elif visible(level):
        write_log(message, level)


def render_log():
    output.config(state="normal")
    output.delete("1.0", "end")
    output.config(state="disabled")
    for message, level in log_entries:
        if visible(level): write_log(message, level)


def clear_log():
    log_entries.clear()
    render_log()


def update_controls():
    connected = current_status == "connected"
    running = proxy_port is not None
    warp_switch.set(1 if connected else 0)
    proxy_switch.set(1 if running else 0)
    warp_button.configure(state="disabled" if current_status in ("connecting", "disconnecting") or warp_command_busy else "normal")
    proxy_button.configure(state="normal" if running or connected else "disabled")
    launch_btn.configure(state="normal" if running and connected else "disabled")
    menu.entryconfigure("Launch application…", state="normal" if running and connected else "disabled")
    menu.entryconfigure("Copy proxy URL", state="normal" if running else "disabled")
    menu.entryconfigure("Copy PowerShell env", state="normal" if running else "disabled")
    port_entry.configure(state="disabled" if running else "normal")


def update_ui():
    global current_status, proxy_port, proxy_since, active_connections, warp_command_busy
    changed = False
    try:
        while True:
            kind, value = events.get_nowait()
            if kind == "status":
                current_status = value
                status_text.set("●  " + value.upper())
                status_label.config(fg=GREEN if value == "connected" else ("#f07178" if value in ("error", "disconnected") else AMBER))
                changed = True
            elif kind == "warp_busy":
                warp_command_busy = value
                changed = True
            elif kind == "proxy":
                proxy_port = value
                proxy_since = time.monotonic() if value is not None else None
                proxy_text.set("●  Listening on 127.0.0.1:" + str(value) if value is not None else "●  Stopped")
                proxy_label.config(fg=GREEN if value is not None else MUTED)
                if value is None: active_connections = 0
                changed = True
            elif kind == "metrics":
                active_connections = value
            elif kind == "history":
                if value:
                    if value in command_history: command_history.remove(value)
                    command_history.insert(0, value)
                    del command_history[10:]
                    command_entry.configure(values=command_history)
            elif kind == "ips":
                ipv4_text.set(value["ipv4"] or "Unavailable")
                ipv6_text.set(value["ipv6"] or "Unavailable")
                prefix_text.set(value["prefix"] or "Unavailable")
                adapter_text.set(value["adapter"])
                checked_text.set(value["time"] or "No successful check")
                comparison_text.set(value["comparison"])
            elif kind == "ips_clear":
                for var in (ipv4_text, ipv6_text, prefix_text, adapter_text): var.set("Not connected")
                comparison_text.set("Waiting for a new connection")
            elif kind == "ip_error":
                for var in (ipv4_text, ipv6_text, prefix_text, adapter_text): var.set("Unavailable")
                comparison_text.set("IP check failed; see Logs")
            elif kind == "ip_busy":
                refresh_ip_button.configure(state="disabled" if value else "normal")
            elif kind == "log":
                append_log(value)
    except queue.Empty:
        pass
    if changed: update_controls()
    if proxy_port is not None:
        elapsed = int(time.monotonic() - proxy_since)
        minutes, seconds = divmod(elapsed, 60)
        hours, minutes = divmod(minutes, 60)
        stats_text.set(f"{active_connections} active  ·  Uptime {hours:02}:{minutes:02}:{seconds:02}")
    else:
        stats_text.set("")
    root.after(100, update_ui)

def close_app():
    async def cleanup():
        await proxy.stop()
        current = asyncio.current_task()
        tasks = [task for task in asyncio.all_tasks() if task != current]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    future = submit(cleanup())

    def finish():
        if not future.done():
            root.after(100, finish)
            return
        loop.call_soon_threadsafe(loop.stop)
        root.destroy()

    finish()

#main window
BG = "#0b1212"
CARD = "#142020"
BORDER = "#253938"
GREEN = "#70e6b2"
TEXT = "#e7f3ed"
MUTED = "#9eb3ac"
AMBER = "#eabf79"

#Windows otherwise groups this window under the Python executable icon
if sys.platform == "win32":
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("espress0.warpproxy.launcher")
    except (OSError, AttributeError) as error:
        log("Could not set Windows taskbar identity: " + str(error))

root = tk.Tk()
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
root.title("Espress0's WARP Proxy")
root.geometry("400x660")
root.minsize(380, 580)
root.configure(bg=BG)
status_text = tk.StringVar(value="●  CHECKING")
warp_command_busy = False
stats_text = tk.StringVar(value="")
toast_text = tk.StringVar(value="")
log_filter = tk.StringVar(value="all")
autoscroll = tk.BooleanVar(value=True)
proxy_text = tk.StringVar(value="●  Stopped")
port_text = tk.StringVar(value=str(config["port"]))
address_text = tk.StringVar(value="Configured: 127.0.0.1:" + port_text.get())
port_text.trace_add("write", lambda *args: address_text.set("Configured: 127.0.0.1:" + port_text.get()))
ipv4_text = tk.StringVar(value="Not checked")
ipv6_text = tk.StringVar(value="Not checked")
prefix_text = tk.StringVar(value="Not checked")
adapter_text = tk.StringVar(value="Not checked")
checked_text = tk.StringVar(value="Never")
comparison_text = tk.StringVar(value="No prior connection to compare")

#compact layout inspired by the switch-led mockup
BLUE = "#299e77"
BLUE_HOVER = "#36b989"
warp_switch = tk.IntVar(value=0)
proxy_switch = tk.IntVar(value=0)


def label(parent, text="", size=10, color=TEXT, bg=CARD, bold=False, **kwargs):
    weight = "bold" if bold else "normal"
    return tk.Label(parent, text=text, bg=bg, fg=color, font=("Segoe UI", size, weight), **kwargs)


def button(parent, text, command, primary=False, width=88):
    return ctk.CTkButton(parent, text=text, command=command, fg_color=BLUE if primary else "#263d38",
                         text_color=TEXT, hover_color=BLUE_HOVER if primary else "#35544b",
                         corner_radius=10, height=31, width=width, font=("Segoe UI", 12, "bold"))


def card(parent):
    return ctk.CTkFrame(parent, fg_color=CARD, border_color=BORDER, border_width=1, corner_radius=16)


def show_diagnostics():
    diag_win.deiconify()
    diag_win.lift()
    diag_win.focus_set()


def show_about():
    messagebox.showinfo("About & limits", "Espress0's WARP Proxy\n\nNot a kill switch. A WARP status or IP check does not prove a destination uses the tunnel.\n\nApplications can ignore the proxy and connect directly. The localhost proxy is unauthenticated.")


def open_window(win):
    win.deiconify()
    win.lift()
    win.focus_set()


def show_launcher():
    open_window(launch_win)
    command_entry.focus_set()


def show_ip_details():
    open_window(ip_win)


def show_port_settings():
    settings_port.set(port_text.get())
    port_error.set("")
    open_window(port_win)


def save_port():
    if proxy_port is not None:
        port_error.set("Stop the proxy before changing the port.")
        return
    try:
        port = int(settings_port.get().strip())
        if not 1 <= port <= 65535: raise ValueError()
    except ValueError:
        port_error.set("Port must be between 1 and 65535.")
        return
    port_text.set(str(port))
    port_win.withdraw()


#top bar: settings and diagnostics live in the menu
header = tk.Frame(root, bg=BG, padx=17, pady=10)
header.pack(fill="x")
label(header, "E W P", 10, MUTED, BG, True).pack(side="left")
menu_button = button(header, "⋮", lambda: menu.tk_popup(menu_button.winfo_rootx(), menu_button.winfo_rooty() + menu_button.winfo_height()), width=36)
menu_button.pack(side="right")
menu = tk.Menu(root, tearoff=0, bg=CARD, fg=TEXT, activebackground=BORDER, activeforeground=TEXT)
menu.add_command(label="Launch application…", command=show_launcher)
menu.add_separator()
menu.add_command(label="WARP IP details", command=show_ip_details)
menu.add_command(label="Port settings", command=show_port_settings)
menu.add_command(label="Diagnostics", command=show_diagnostics)
menu.add_separator()
menu.add_command(label="Copy proxy URL", command=copy_url)
menu.add_command(label="Copy PowerShell env", command=copy_env)
menu.add_separator()
menu.add_command(label="About & limits", command=show_about)
menu.add_command(label="Quit", command=close_app)

frame = tk.Frame(root, bg=BG, padx=16)
frame.pack(fill="both", expand=True)
center = tk.Frame(frame, bg=BG)
center.pack(fill="x", expand=True)
header_icon = icon_image.subsample(2, 2)
tk.Label(center, image=header_icon, bg=BG, borderwidth=0).pack()
label(center, "WARP Proxy", 21, TEXT, BG, True).pack(pady=(5, 8))
warp_button = ctk.CTkSwitch(center, text="", variable=warp_switch, command=warp_toggle,
                            width=84, height=34, switch_width=78, switch_height=34,
                            progress_color=GREEN, fg_color="#33423e", button_color="#ffffff", button_hover_color="#e7f3ed")
warp_button.pack(pady=(0, 6))
status_label = label(center, size=12, color=AMBER, bg=BG, bold=True, textvariable=status_text)
status_label.pack()
label(center, size=9, color=MUTED, bg=BG, textvariable=proxy_text).pack(pady=(3, 0))
label(center, size=9, color=MUTED, bg=BG, textvariable=stats_text).pack(pady=(2, 0))

#IP details and port settings are created once so updates continue while hidden
ip_win = tk.Toplevel(root)
ip_win.title("WARP IP details")
ip_win.geometry("560x300")
ip_win.minsize(440, 280)
ip_win.configure(bg=BG)
ip_win.withdraw()
ip_win.protocol("WM_DELETE_WINDOW", ip_win.withdraw)
ip_inner = tk.Frame(ip_win, bg=BG, padx=20, pady=16)
ip_inner.pack(fill="both", expand=True)
ip_head = tk.Frame(ip_inner, bg=BG)
ip_head.pack(fill="x", pady=(0, 12))
label(ip_head, "WARP IP details", 14, TEXT, BG, True).pack(side="left")
refresh_ip_button = button(ip_head, "Check IPs", refresh_button, width=80)
refresh_ip_button.pack(side="right")
ip_grid = tk.Frame(ip_inner, bg=BG)
ip_grid.pack(fill="x")
ip_grid.columnconfigure(1, weight=1)
for row, (title, variable) in enumerate((("Public IPv4", ipv4_text), ("Public IPv6", ipv6_text),
                                         ("Public IPv6 /64", prefix_text), ("WARP adapter IPv6", adapter_text),
                                         ("Last successful", checked_text), ("After reconnect", comparison_text))):
    label(ip_grid, title, 9, MUTED, BG).grid(row=row, column=0, sticky="nw", padx=(0, 14), pady=3)
    label(ip_grid, size=9, color=TEXT, bg=BG, textvariable=variable, anchor="w", justify="left", wraplength=365).grid(row=row, column=1, sticky="ew", pady=3)
label(ip_inner, "IP checks do not prove WARP routing.", 9, AMBER, BG).pack(anchor="w", pady=(12, 0))

port_win = tk.Toplevel(root)
port_win.title("Port settings")
port_win.geometry("350x210")
port_win.resizable(False, False)
port_win.configure(bg=BG)
port_win.withdraw()
port_win.protocol("WM_DELETE_WINDOW", port_win.withdraw)
settings_port = tk.StringVar(value=port_text.get())
port_error = tk.StringVar(value="")
label(port_win, "Local proxy port", 13, TEXT, BG, True).pack(pady=(20, 3))
label(port_win, "Listening on 127.0.0.1 only", 9, MUTED, BG).pack()
port_entry = ttk.Entry(port_win, width=8, font=("Consolas", 12), textvariable=settings_port, justify="center")
port_entry.pack(pady=(12, 5), ipady=3)
port_entry.bind("<Return>", lambda event: save_port())
label(port_win, size=9, color="#f07178", bg=BG, textvariable=port_error).pack()
button(port_win, "Save", save_port, True).pack(pady=8)

#proxy switch and copy actions
label(frame, "Status ≠ route verification · Not a kill switch", 8, AMBER, BG).pack(side="bottom", pady=(0, 8))
proxy_card = card(frame)
proxy_card.pack(fill="x", padx=5, pady=(0, 10), side="bottom")
proxy_inner = tk.Frame(proxy_card, bg=CARD)
proxy_inner.pack(fill="x", padx=15, pady=12)
proxy_head = tk.Frame(proxy_inner, bg=CARD)
proxy_head.pack(fill="x")
proxy_info = tk.Frame(proxy_head, bg=CARD)
proxy_info.pack(side="left", fill="x", expand=True)
label(proxy_info, "Local proxy", 12, TEXT, CARD, True).pack(anchor="w")
proxy_label = label(proxy_info, size=9, color=MUTED, textvariable=proxy_text)
proxy_label.pack(anchor="w", pady=(3, 0))
proxy_button = ctk.CTkSwitch(proxy_head, text="", variable=proxy_switch, command=proxy_toggle,
                             width=55, height=28, switch_width=52, switch_height=28,
                             progress_color=GREEN, fg_color="#33423e", button_color="#ffffff")
proxy_button.pack(side="right")

#launcher is kept in the menu, with the same per-process environment handling
launch_win = tk.Toplevel(root)
launch_win.title("Launch application")
launch_win.geometry("560x210")
launch_win.minsize(480, 200)
launch_win.configure(bg=BG)
launch_win.withdraw()
launch_win.protocol("WM_DELETE_WINDOW", launch_win.withdraw)
launch_inner = tk.Frame(launch_win, bg=BG, padx=20, pady=18)
launch_inner.pack(fill="both", expand=True)
label(launch_inner, "Launch an app through the proxy", 13, TEXT, BG, True).pack(anchor="w")
label(launch_inner, "Sets proxy variables for this process only. Apps may ignore them.", 9, MUTED, BG, wraplength=510, justify="left").pack(anchor="w", pady=(4, 10))
launch_row = tk.Frame(launch_inner, bg=BG)
launch_row.pack(fill="x")
command_entry = ttk.Combobox(launch_row, font=("Consolas", 10), values=[])
command_entry.set(config["command"])
command_entry.pack(side="left", fill="x", expand=True, ipady=5)
command_entry.bind("<Return>", launch_button)
button(launch_row, "Browse…", browse_button).pack(side="left", padx=(7, 0))
launch_btn = button(launch_inner, "Launch →", launch_button, True)
launch_btn.pack(anchor="e", pady=(10, 0))

#diagnostics remain available without covering the main controls
diag_win = tk.Toplevel(root)
diag_win.title("Diagnostics")
diag_win.geometry("760x460")
diag_win.configure(bg=BG)
diag_win.withdraw()
diag_win.protocol("WM_DELETE_WINDOW", diag_win.withdraw)
log_heading = tk.Frame(diag_win, bg=BG, padx=12, pady=10)
log_heading.pack(fill="x")
label(log_heading, "Diagnostics", 13, TEXT, BG, True).pack(side="left")
button(log_heading, "Copy log", lambda: copy_text("\n".join(message for message, level in log_entries if visible(level))), width=75).pack(side="right", padx=(5, 0))
button(log_heading, "Clear", clear_log, width=60).pack(side="right")
filter_bar = tk.Frame(diag_win, bg=BG, padx=12)
filter_bar.pack(fill="x", pady=(0, 8))
label(filter_bar, size=9, color=MUTED, bg=BG, textvariable=stats_text).pack(side="right", padx=(0, 10))
for value, text in (("all", "All"), ("warn", "Warnings+"), ("error", "Errors")):
    ttk.Radiobutton(filter_bar, text=text, value=value, variable=log_filter, command=render_log).pack(side="left", padx=(0, 6))
ttk.Checkbutton(filter_bar, text="Auto-scroll", variable=autoscroll).pack(side="right")
log_box = tk.Frame(diag_win, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
log_box.pack(fill="both", expand=True, padx=12, pady=(0, 12))
scrollbar = ttk.Scrollbar(log_box)
scrollbar.pack(side="right", fill="y")
output = tk.Text(log_box, state="disabled", wrap="word", bg="#101b1a", fg="#b7cdc3",
                 insertbackground=TEXT, relief="flat", padx=12, pady=10,
                 font=("Consolas", 10), yscrollcommand=scrollbar.set)
output.pack(fill="both", expand=True)
scrollbar.config(command=output.yview)
output.tag_config("info", foreground="#b7cdc3")
output.tag_config("ok", foreground=GREEN)
output.tag_config("warn", foreground=AMBER)
output.tag_config("error", foreground="#f07178")
update_controls()

print_banner() #also works when the launcher starts from a terminal
threading.Thread(target=loop.run_forever, daemon=True).start()
root.protocol("WM_DELETE_WINDOW", close_app)
root.after(100, update_ui)
submit(initialize())
if config_error:
    log("Configuration error; using defaults: " + config_error)
log("WARP status does not prove routing. No OS kill switch is installed.")
root.mainloop()
