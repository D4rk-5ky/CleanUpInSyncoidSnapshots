#!/usr/bin/env python3
"""Real local stand-in services for the sandbox: an MQTT broker and an SMTP sink.

Both listen on 127.0.0.1 only. The broker is amqtt (a full MQTT 3.1.1 broker) with
password authentication and anonymous access disabled; tests observe it as an
ordinary subscribing client. The SMTP sink is aiosmtpd
and stores each received message as ``mail-<n>.eml``. Ports are written to
``services.env`` once both are accepting connections. Stop with SIGTERM.

Usage: sandbox_services.py STATE_DIR MQTT_USER MQTT_PASSWORD_FILE
"""
import asyncio
import os
import signal
import socket
import sys
from pathlib import Path


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def main(state_dir: Path, user: str, password_file: Path) -> None:
    from aiosmtpd.controller import Controller
    from amqtt.broker import Broker
    from pwdlib import PasswordHash

    password = password_file.read_text().strip()
    users = state_dir / "mqtt-users"
    users.write_text(f"{user}:{PasswordHash.recommended().hash(password)}\n")
    users.chmod(0o600)
    mqtt_port, smtp_port = free_port(), free_port()
    config = {
        "listeners": {"default": {"type": "tcp", "bind": f"127.0.0.1:{mqtt_port}"}},
        "plugins": {
            "amqtt.plugins.authentication.AnonymousAuthPlugin": {"allow_anonymous": False},
            "amqtt.plugins.authentication.FileAuthPlugin": {"password_file": str(users)},
        },
    }
    broker = Broker(config)
    await broker.start()
    mail_dir = state_dir / "mail"
    mail_dir.mkdir(exist_ok=True)

    class Sink:
        count = 0

        async def handle_DATA(self, server, session, envelope):
            Sink.count += 1
            (mail_dir / f"mail-{os.getpid()}-{Sink.count}.eml").write_bytes(envelope.original_content)
            return "250 OK"

    smtp = Controller(Sink(), hostname="127.0.0.1", port=smtp_port)
    smtp.start()
    (state_dir / "services.env").write_text(f"MQTT_PORT={mqtt_port}\nSMTP_PORT={smtp_port}\n")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await stop.wait()
    smtp.stop()
    try:
        # amqtt can wait a long time for lingering client sessions; never outlive the test run.
        await asyncio.wait_for(broker.shutdown(), timeout=8)
    except Exception as exc:  # includes TimeoutError
        print(f"broker shutdown did not finish cleanly: {type(exc).__name__}", file=sys.stderr)


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])))
