"""
Unix socket IPC server.

Commands: TOGGLE, END_SESSION, STATUS, QUIT
Socket at /tmp/stacy.sock, permissions 0700.
"""

import asyncio
import json
import os

from stacy.log import get_logger

log = get_logger("core.ipc")


class IPCServer:
    def __init__(self, socket_path: str, handlers: dict):
        """
        Args:
            socket_path: Path to the Unix domain socket.
            handlers: Dict of {COMMAND: async_handler_fn} where handler returns str or dict.
        """
        self._socket_path = socket_path
        self._handlers = handlers
        self._server = None
        log.debug("IPCServer initialized (socket=%s, commands=%s)",
                 socket_path, list(handlers.keys()))

    async def start(self):
        """Start the IPC server. Removes stale sockets first."""
        if os.path.exists(self._socket_path):
            log.warning("Removing stale socket: %s", self._socket_path)
            os.remove(self._socket_path)

        self._server = await asyncio.start_unix_server(
            self._handle_client, path=self._socket_path
        )
        os.chmod(self._socket_path, 0o700)
        log.debug("IPC server listening on %s", self._socket_path)

    async def stop(self):
        """Stop the server and clean up socket file."""
        if self._server:
            self._server.close()
            await self._server.wait_closed()
            log.debug("IPC server stopped")
        try:
            os.remove(self._socket_path)
        except FileNotFoundError:
            pass

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        """Handle a single IPC client connection."""
        try:
            import time
            t0 = time.monotonic()
            data = await asyncio.wait_for(reader.read(1024), timeout=5.0)
            command = data.decode().strip().upper()
            log.debug("IPC command received: %s (%d bytes)", command, len(data))

            handler = self._handlers.get(command)
            if handler:
                response = await handler()
                reply = response if isinstance(response, str) else json.dumps(response)
            else:
                log.warning("Unknown IPC command: %s", command)
                reply = "UNKNOWN_COMMAND"

            writer.write(reply.encode())
            await writer.drain()
            elapsed = (time.monotonic() - t0) * 1000
            log.debug("IPC replied: %s (%.0fms)", reply[:200], elapsed)

        except asyncio.TimeoutError:
            log.warning("IPC client timeout (no data within 5s)")
        except Exception as e:
            log.error("IPC handler error: %s", e)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
