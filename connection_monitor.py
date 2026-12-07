#Keep proxy shutdown tied to observed WARP status, not to the UI.
async def check_and_stop(gate, proxy, stop_proxy, log):
    connected = await gate()
    if not connected and proxy.server:
        log("WARP disconnected or status unavailable. Stopping proxy and closing connections.")
        await stop_proxy()
    return connected
