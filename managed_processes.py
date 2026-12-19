"""Operations on EWP-owned child process handles, never arbitrary PIDs."""
import asyncio


async def stop_selected(process, alive, kill, cleanup):
    # Identity matters: a PID could have been reused since the last UI snapshot.
    if not any(candidate is process for candidate in alive()):
        return "missing"
    if not await asyncio.to_thread(kill, process):
        return "failed"
    await cleanup()
    return "stopped"
