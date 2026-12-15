import argparse
import asyncio
import logging
import os
import signal
from pathlib import Path

from .server import Agent, listen


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="HiFi Bluetooth local control agent")
    parser.add_argument("--socket", type=Path, default=os.getenv("HIFI_AGENT_SOCKET", "/mnt/bindmounts/hifi-agent/control.sock"))
    parser.add_argument("--peer-uid", type=int, default=os.getenv("HIFI_AGENT_PEER_UID", "101000"))
    parser.add_argument("--adapter", default=os.getenv("HIFI_AGENT_ADAPTER", "hci0"))
    parser.add_argument("--bluealsa-service", default=os.getenv("HIFI_AGENT_BLUEALSA_SERVICE", "org.bluealsa"))
    parser.add_argument("--bridge-unit", default=os.getenv("HIFI_AGENT_BRIDGE_UNIT", "hifi-bluetooth.service"))
    parser.add_argument("--id-key", type=Path, default=os.getenv("HIFI_AGENT_ID_KEY", "/var/lib/hifi-agent/device-id.key"))
    parser.add_argument("--enable-writes", action="store_true", default=os.getenv("HIFI_AGENT_WRITES") == "1")
    parser.add_argument("--enable-pcm-controls", action="store_true", default=os.getenv("HIFI_AGENT_PCM_CONTROLS") == "1")
    args = parser.parse_args()
    if args.peer_uid < 0 or not args.socket.is_absolute() or not args.id_key.is_absolute():
        parser.error("provide a nonnegative host-mapped peer UID and absolute paths")
    return args


async def run(args: argparse.Namespace) -> None:
    from .dbus_adapter import BluetoothBus

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, stop.set)
    bus = BluetoothBus(
        adapter=args.adapter,
        bluealsa_service=args.bluealsa_service,
        bridge_unit=args.bridge_unit,
        writable=args.enable_writes,
        key_path=args.id_key,
        pcm_controls=args.enable_pcm_controls,
    )
    agent = Agent(bus, writable=args.enable_writes, peer_uid=args.peer_uid)
    # Reserve the listener before changing BlueZ state. A second agent cannot
    # reset discoverability or register as the default agent.
    async with listen(args.socket, agent) as server:
        try:
            await agent.start()
            await server.start_serving()
            logging.info("Bluetooth agent ready in %s mode", "write" if args.enable_writes else "read-only")
            await stop.wait()
        finally:
            server.close()
            await agent.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    args = parse_args()
    try:
        asyncio.run(run(args))
    except (OSError, ValueError):
        logging.error("Bluetooth agent could not acquire its socket or configuration")
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
