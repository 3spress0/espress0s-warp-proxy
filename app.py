#imports
import asyncio
import concurrent.futures
import queue
import threading
import tkinter as tk
from tkinter import ttk, messagebox

from banner import banner, print_banner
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
    events.put(("log", str(text)))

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
                status_text.set("WARP: " + value)
            elif kind == "proxy":
                proxy_text.set(value)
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
root = tk.Tk()
root.title("Espress0's WARP Proxy")
root.geometry("760x740")
status_text = tk.StringVar(value="WARP: discovering CLI...")
proxy_text = tk.StringVar(value="Proxy: stopped")

frame = ttk.Frame(root, padding=12)
frame.pack(fill="both", expand=True)

#Tkinter doesn't understand ANSI codes, so give the blocks their own colour
banner_text = tk.Text(frame, height=len(banner), width=41, font=("Consolas", 9),
                      background="#092f22", foreground="#11ee8a", borderwidth=0,
                      highlightthickness=0, wrap="none")
for line in banner:
    banner_text.insert("end", line + "\n")
banner_text.config(state="disabled")
banner_text.pack(anchor="w", pady=(0, 5))

ttk.Label(frame, textvariable=status_text).pack(anchor="w")
ttk.Label(frame, textvariable=proxy_text).pack(anchor="w", pady=(2, 8))

row = ttk.Frame(frame)
row.pack(fill="x")
ttk.Button(row, text="Connect WARP", command=lambda: submit(warp_action("connect"))).pack(side="left")
ttk.Button(row, text="Disconnect WARP", command=lambda: submit(warp_action("disconnect"))).pack(side="left", padx=5)

row = ttk.Frame(frame)
row.pack(fill="x", pady=8)
ttk.Label(row, text="127.0.0.1 port:").pack(side="left")
port_entry = ttk.Entry(row, width=8)
port_entry.insert(0, str(config["port"]))
port_entry.pack(side="left", padx=5)
ttk.Button(row, text="Start proxy", command=start_button).pack(side="left")
ttk.Button(row, text="Stop proxy", command=lambda: submit(stop_proxy())).pack(side="left", padx=5)

ttk.Label(frame, text="Application command (quote paths with spaces):").pack(anchor="w")
row = ttk.Frame(frame)
row.pack(fill="x", pady=(3, 8))
command_entry = ttk.Entry(row)
command_entry.insert(0, config["command"])
command_entry.pack(side="left", fill="x", expand=True)
ttk.Button(row, text="Launch", command=launch_button).pack(side="left", padx=5)

ttk.Label(frame, text="Diagnostics (Windows routing; no routing guarantee):").pack(anchor="w")
output = tk.Text(frame, height=15, state="disabled", wrap="word")
output.pack(fill="both", expand=True)

print_banner() #also works when the launcher starts from a terminal
threading.Thread(target=loop.run_forever, daemon=True).start()
root.protocol("WM_DELETE_WINDOW", close_app)
root.after(100, update_ui)
submit(initialize())
if config_error:
    log("Configuration error; using defaults: " + config_error)
log("WARP status does not prove routing. No OS kill switch is installed.")
root.mainloop()
