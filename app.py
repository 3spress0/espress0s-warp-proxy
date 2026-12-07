#imports
import asyncio
import concurrent.futures
import queue
import sys
from datetime import datetime
from pathlib import Path
import threading
import tkinter as tk
from tkinter import ttk, messagebox

from banner import print_banner
from config import load
from launcher import launch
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
    global warp_status, last_status_error
    if cli_lock is None:
        return False
    try:
        async with cli_lock:
            status, detail = await asyncio.to_thread(warp.status)
        last_status_error = None
        if status != warp_status:
            warp_status = status
            events.put(("status", status))
            log("WARP status: " + detail)
        return status == "connected"
    except Exception as error:
        if str(error) != last_status_error:
            log("WARP status check failed: " + str(error))
        last_status_error = str(error)
        warp_status = "unknown"
        events.put(("status", "unknown"))
        return False

proxy = LocalProxy(check_warp, log)

async def initialize():
    global cli_lock
    cli_lock = asyncio.Lock()
    try:
        commands = await asyncio.to_thread(warp.discover)
        log("CLI: " + str(warp.path))
        log("Discovered commands: " + (", ".join(sorted(commands)) or "(none)"))
        log("CLI help:\n" + warp.discovery)
    except Exception as error:
        log("CLI discovery failed: " + str(error))

    while True:
        connected = await check_warp()
        if not connected and proxy.server:
            log("WARP disconnected or status unavailable. Stopping proxy and closing connections.")
            await stop_proxy()
        await asyncio.sleep(config["poll_seconds"])

async def warp_action(command):
    if cli_lock is None:
        log("WARP discovery is not ready yet")
        return
    if command == "disconnect":
        await stop_proxy()
    try:
        async with cli_lock:
            result = await asyncio.to_thread(warp.invoke, command)
        log("WARP " + command + ": " + result)
    except Exception as error:
        log("WARP " + command + " failed: " + str(error))
    await check_warp()

def start_button():
    try:
        port = int(port_entry.get())
        if not 1 <= port <= 65535:
            raise ValueError()
    except ValueError:
        messagebox.showerror("Invalid port", "Choose a port between 1 and 65535.")
        return
    submit(start_proxy(port))

async def start_proxy(port):
    try:
        host, actual_port = await proxy.start("127.0.0.1", port)
        events.put(("proxy", "Proxy: listening on " + host + ":" + str(actual_port)))
        log("Proxy started at http://" + host + ":" + str(actual_port))
    except Exception as error:
        log("Could not start proxy: " + str(error))

async def stop_proxy():
    await proxy.stop()
    events.put(("proxy", "Proxy: stopped"))

def launch_button():
    submit(launch_app(command_entry.get()))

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
    except Exception as error:
        log("Launch failed: " + str(error))

def update_ui():
    try:
        while True:
            kind, value = events.get_nowait()
            if kind == "status":
                status_text.set(value.upper())
                status_label.config(fg=GREEN if value == "connected" else AMBER)
            elif kind == "proxy":
                proxy_text.set(value.removeprefix("Proxy: "))
                proxy_label.config(fg=GREEN if value.startswith("Proxy: listening") else AMBER)
            else:
                output.config(state="normal")
                output.insert("end", value + "\n")
                output.see("end")
                output.config(state="disabled")
    except queue.Empty:
        pass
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
root.geometry("980x820")
root.minsize(780, 700)
root.configure(bg=BG)
status_text = tk.StringVar(value="CHECKING")
proxy_text = tk.StringVar(value="stopped")

#small helpers so the widgets don't become a wall of colour settings
def label(parent, text="", size=10, color=TEXT, bg=CARD, bold=False, **kwargs):
    weight = "bold" if bold else "normal"
    return tk.Label(parent, text=text, bg=bg, fg=color, font=("Segoe UI", size, weight), **kwargs)

def button(parent, text, command, primary=False):
    style = "Accent.TButton" if primary else "TButton"
    return ttk.Button(parent, text=text, command=command, style=style, cursor="hand2")

def card(parent):
    return tk.Frame(parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=18, pady=15)

frame = tk.Frame(root, bg=BG, padx=28, pady=22)
frame.pack(fill="both", expand=True)

#header + the block banner
header = tk.Frame(frame, bg=BG)
header.pack(fill="x", pady=(0, 18))
heading = tk.Frame(header, bg=BG)
heading.pack(side="left", fill="x", expand=True)
label(heading, "E W P   /   LOCAL CONNECTION", 9, GREEN, BG, True).pack(anchor="w")
label(heading, "WARP Proxy", 25, TEXT, BG, True).pack(anchor="w", pady=(3, 1))
label(heading, "A small local gateway for your applications.", 10, MUTED, BG).pack(anchor="w")

header_icon = icon_image.subsample(3, 3)
tk.Label(header, image=header_icon, bg=BG, borderwidth=0).pack(side="right", padx=(10, 0))

#connection cards
cards = tk.Frame(frame, bg=BG)
cards.pack(fill="x")
cards.columnconfigure(0, weight=1, uniform="cards")
cards.columnconfigure(1, weight=1, uniform="cards")
warp_card = card(cards)
warp_card.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
proxy_card = card(cards)
proxy_card.grid(row=0, column=1, sticky="nsew", padx=(7, 0))

label(warp_card, "01   /   CLOUDFLARE WARP", 9, MUTED, CARD, True).pack(anchor="w")
status_label = label(warp_card, size=17, color=AMBER, bold=True, textvariable=status_text)
status_label.pack(anchor="w", pady=(8, 0))
label(warp_card, "Managed through the installed WARP CLI", 9, MUTED).pack(anchor="w", pady=(2, 12))
warp_actions = tk.Frame(warp_card, bg=CARD)
warp_actions.pack(anchor="w")
button(warp_actions, "Connect", lambda: submit(warp_action("connect")), True).pack(side="left")
button(warp_actions, "Disconnect", lambda: submit(warp_action("disconnect"))).pack(side="left", padx=(7, 0))

label(proxy_card, "02   /   LOCAL PROXY", 9, MUTED, CARD, True).pack(anchor="w")
proxy_label = label(proxy_card, size=15, color=AMBER, bold=True, textvariable=proxy_text)
proxy_label.pack(anchor="w", pady=(8, 0))
port_row = tk.Frame(proxy_card, bg=CARD)
port_row.pack(anchor="w", pady=(5, 11))
label(port_row, "127.0.0.1 :", 10, MUTED).pack(side="left")
port_entry = ttk.Entry(port_row, width=7, font=("Consolas", 11))
port_entry.insert(0, str(config["port"]))
port_entry.pack(side="left", padx=(8, 0), ipady=3)
proxy_actions = tk.Frame(proxy_card, bg=CARD)
proxy_actions.pack(anchor="w")
button(proxy_actions, "Start proxy", start_button, True).pack(side="left")
button(proxy_actions, "Stop", lambda: submit(stop_proxy())).pack(side="left", padx=(7, 0))

#launch command
launch_card = card(frame)
launch_card.pack(fill="x", pady=(14, 0))
launch_heading = tk.Frame(launch_card, bg=CARD)
launch_heading.pack(fill="x")
label(launch_heading, "03   /   APPLICATION LAUNCHER", 9, MUTED, CARD, True).pack(side="left")
label(launch_heading, "Proxy environment variables only", 9, MUTED).pack(side="right")
launch_row = tk.Frame(launch_card, bg=CARD)
launch_row.pack(fill="x", pady=(10, 0))
command_entry = ttk.Entry(launch_row, font=("Consolas", 10))
command_entry.insert(0, config["command"])
command_entry.pack(side="left", fill="x", expand=True, ipady=9)
button(launch_row, "Launch app  →", launch_button, True).pack(side="left", padx=(8, 0))
label(launch_card, "Quote paths with spaces. Applications may ignore proxy settings.", 9, MUTED).pack(anchor="w", pady=(8, 0))

#diagnostics
log_head = tk.Frame(frame, bg=BG)
log_head.pack(fill="x", pady=(19, 7))
label(log_head, "DIAGNOSTICS", 10, TEXT, BG, True).pack(side="left")
label(log_head, "Also printed to your terminal", 9, MUTED, BG).pack(side="right")
log_box = tk.Frame(frame, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
log_box.pack(fill="both", expand=True)
scrollbar = ttk.Scrollbar(log_box)
scrollbar.pack(side="right", fill="y")
output = tk.Text(log_box, height=6, state="disabled", wrap="word", bg="#101b1a", fg="#b7cdc3",
                 insertbackground=TEXT, relief="flat", padx=12, pady=10,
                 font=("Consolas", 9), yscrollcommand=scrollbar.set)
output.pack(fill="both", expand=True)
scrollbar.config(command=output.yview)
label(frame, "WARP status ≠ route verification  •  This is not a kill switch", 9, AMBER, BG).pack(anchor="w", pady=(9, 0))

print_banner() #also works when the launcher starts from a terminal
threading.Thread(target=loop.run_forever, daemon=True).start()
root.protocol("WM_DELETE_WINDOW", close_app)
root.after(100, update_ui)
submit(initialize())
if config_error:
    log("Configuration error; using defaults: " + config_error)
log("WARP status does not prove routing. No OS kill switch is installed.")
root.mainloop()
