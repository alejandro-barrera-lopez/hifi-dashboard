import asyncio
import os
from collections.abc import Collection


class AdapterUnavailable(Exception):
    """The local interface did not return usable data."""


async def run_command(
    *args: str,
    timeout: float,
    return_codes: Collection[int] = (0,),
) -> str:
    """Run an adapter-owned command without exposing raw output on errors."""
    try:
        process = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env={**os.environ, "LC_ALL": "C"},
        )
    except OSError:
        raise AdapterUnavailable from None

    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout)
    except (TimeoutError, asyncio.CancelledError) as error:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        await process.communicate()
        if isinstance(error, asyncio.CancelledError):
            raise
        raise AdapterUnavailable from None

    if process.returncode not in return_codes:
        raise AdapterUnavailable
    return output.decode("utf-8", errors="replace")
