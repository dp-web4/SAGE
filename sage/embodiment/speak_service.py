#!/usr/bin/env python3
"""The body's voice, as a service of the machine (SAGE #834).

A being speaks by playing sound through the machine's audio session. That session belongs to the account the
desktop and the cortex run as, and another uid cannot reach it. So a being with an account of its own cannot
play sound itself, and should not be made able to: the speaker, like the camera and the ears, is the machine's
body, not any one entity's.

This service runs as the machine's account, where the audio session is. A being's `speak` hands it the words
over a unix socket; the service synthesizes and plays them exactly as the being's own process used to
(gateway/body.speak: the chosen voice, the required speaker, the ear muted for its own voice and the listening
window opened after), and answers with what happened.

    python3 -m sage.embodiment.speak_service serve --socket <path> --allow-uid <a being's uid> [--allow-uid ...]

WHO MAY SPEAK. The kernel names the caller's uid (SO_PEERCRED); only the uids given are served. The words are
cleaned and length-capped here too, whatever the caller did: this side is the one that makes the sound.

One request per connection, one utterance at a time: a JSON line in, a JSON line out. While an utterance
plays (up to a minute), another caller's question waits and may time out as "not answering". That is accepted
for one being per machine.
  {"op": "provider"}                 -> {"live": bool, "why": str}
  {"op": "speaker"}                  -> {"name": str}
  {"op": "speak", "text": "..."}     -> {"chars", "seconds", "engine"} or {"error": str}
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import struct
import sys
from pathlib import Path
from typing import Callable, Iterable, Optional

MAX_REQUEST = 16 * 1024
READ_TIMEOUT_S = 10
SOCKET_NAME = "speak.sock"


def peer_uid(conn: socket.socket) -> int:
    cred = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    return struct.unpack("3i", cred)[1]


def handle(req: dict, caller: int, allow: Iterable[int], body=None) -> dict:
    """Decide and perform one request. `body` is gateway.body (given in tests)."""
    if caller not in set(allow):
        return {"error": f"uid {caller} is not an entity this body speaks for"}
    if body is None:
        from sage.gateway import body
    op = req.get("op")
    if op == "provider":
        prov = body.speak_provider()
        return {"live": bool(prov.get("live")), "why": str(prov.get("why") or "")}
    if op == "speaker":
        return {"name": body.speaker_name()}
    if op != "speak":
        return {"error": "a request is provider, speaker or speak"}
    text = body.clean_speech(req.get("text"))
    if not text:
        return {"error": "there were no words to say"}
    if len(text) > body.SPEAK_MAX_CHARS:
        return {"error": f"{len(text)} characters is more than one utterance ({body.SPEAK_MAX_CHARS})"}
    prov = body.speak_provider()
    if not prov.get("live"):
        return {"error": f"this body cannot speak aloud ({prov.get('why')})"}
    try:
        done = body.speak(text)
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"[:300]}
    return {k: done[k] for k in ("chars", "seconds", "engine", "fallback_from_neural") if k in done}


def serve(sock_path: str, allow: Iterable[int], once: bool = False, body=None) -> None:
    allow = set(allow)
    Path(sock_path).parent.mkdir(parents=True, exist_ok=True)
    if Path(sock_path).is_socket():
        # A socket file left by a service that ended is replaced. One that still answers is another instance:
        # taking it over would silently leave two services, so this one stops (nomad on #879).
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.settimeout(2)
        try:
            probe.connect(sock_path)
        except OSError:
            os.unlink(sock_path)
        else:
            raise RuntimeError(f"a speak service is already answering at {sock_path}")
        finally:
            probe.close()
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    # 0666: who may connect is not decided by the file's mode (an entity is in no group of the machine's
    # account) but by the kernel's word on the caller's uid, checked on every request.
    old = os.umask(0o111)
    try:
        srv.bind(sock_path)
    finally:
        os.umask(old)
    srv.listen(4)
    while True:
        conn, _ = srv.accept()
        with conn:
            try:
                caller = peer_uid(conn)
                if caller not in allow:
                    # Before anything is read: the socket is open to every local uid, and one that is not
                    # served must not hold the single line for the read timeout (nomad and hub on #879).
                    conn.sendall(json.dumps(handle({}, caller, allow, body)).encode("utf-8") + b"\n")
                    continue
                conn.settimeout(READ_TIMEOUT_S)
                data = b""
                while b"\n" not in data and len(data) < MAX_REQUEST:
                    chunk = conn.recv(8192)
                    if not chunk:
                        break
                    data += chunk
                conn.settimeout(None)
                try:
                    req = json.loads(data.split(b"\n")[0].decode("utf-8"))
                    reply = handle(req, caller, allow, body) if isinstance(req, dict) else {"error": "not a request"}
                except ValueError:
                    reply = {"error": "not a request"}
                conn.sendall(json.dumps(reply).encode("utf-8") + b"\n")
            except OSError:
                pass
        if once:
            break
    srv.close()


def ask(sock_path: str, req: dict, timeout: float) -> dict:
    """An entity's side: one request to the body's voice. Raises OSError if the service cannot be reached."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
        c.settimeout(timeout)
        c.connect(sock_path)
        c.sendall(json.dumps(req).encode("utf-8") + b"\n")
        data = b""
        while not data.endswith(b"\n"):
            chunk = c.recv(65536)
            if not chunk:
                break
            data += chunk
    try:
        got = json.loads(data.decode("utf-8"))
    except ValueError:
        got = None
    if not isinstance(got, dict):
        raise ConnectionError("the body's voice service closed without an answer")
    return got


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="The machine body's voice, for entities with their own accounts.")
    ap.add_argument("verb", choices=("serve",))
    ap.add_argument("--socket", required=True)
    ap.add_argument("--allow-uid", action="append", type=int, default=[], help="an entity's uid (repeatable)")
    a = ap.parse_args(argv)
    if not a.allow_uid:
        print("--allow-uid is required: with no entity named, nobody could speak", file=sys.stderr)
        return 2
    if os.environ.get("SAGE_SPEAK_SOCKET", "").strip():
        print("SAGE_SPEAK_SOCKET is set here: this process would send every utterance to a speak service, and it "
              "is the speak service. Unset it for this unit.", file=sys.stderr)
        return 2
    try:
        serve(a.socket, a.allow_uid)
    except RuntimeError as e:
        print(str(e), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
