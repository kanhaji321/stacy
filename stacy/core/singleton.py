"""
Singleton enforcement — ensures only one Stacy daemon runs.

If another instance is alive (socket responsive), sends TOGGLE to it and returns False.
Otherwise claims the PID file and returns True.
"""

import os
import signal
import socket

from stacy.log import get_logger

log = get_logger("core.singleton")


def check_singleton(socket_path: str, pid_file: str) -> bool:
    """
    Check if another instance is running.

    Returns:
        True if we can proceed (no other instance).
        False if another instance was found and TOGGLE was sent to it.
    """
    # Check if socket exists and is responsive
    if os.path.exists(socket_path):
        log.info("Found existing socket at %s, checking if alive...", socket_path)
        try:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(2)
            sock.connect(socket_path)
            sock.sendall(b"TOGGLE")
            response = sock.recv(1024).decode()
            sock.close()
            log.info("Running instance found, sent TOGGLE. Response: %s", response)
            return False
        except (ConnectionRefusedError, socket.timeout, OSError):
            log.info("Stale socket found, removing")
            try:
                os.remove(socket_path)
            except FileNotFoundError:
                pass

    # Check PID file for zombie processes
    if os.path.exists(pid_file):
        try:
            with open(pid_file) as f:
                old_pid = int(f.read().strip())
            os.kill(old_pid, 0)  # Check if process is alive
            log.warning("PID %d is alive but socket is dead — killing stale process", old_pid)
            try:
                os.kill(old_pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        except (ProcessLookupError, ValueError, FileNotFoundError):
            pass
        try:
            os.remove(pid_file)
        except FileNotFoundError:
            pass

    # Claim PID file
    with open(pid_file, "w") as f:
        f.write(str(os.getpid()))
    log.info("Singleton claimed: PID %d", os.getpid())
    return True


def cleanup_singleton(socket_path: str, pid_file: str, state_file: str):
    """Remove all daemon files on shutdown."""
    for path in [socket_path, pid_file, state_file]:
        try:
            os.remove(path)
            log.debug("Removed: %s", path)
        except FileNotFoundError:
            pass
    log.info("Singleton cleanup done")
