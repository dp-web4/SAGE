#!/usr/bin/env python3
"""The being's side of the wake door (SAGE #834): `python3 -m sage.gateway.wake_door <dir>`.

Run by the being's own user manager when something was left at the door (sage-heartbeat-wake.path). It empties
the door and starts a beat, or arms the next one if a beat is running. See arousal.WAKE_DOOR for why a door.
"""
import json
import sys

from sage.gateway import arousal


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: python3 -m sage.gateway.wake_door <door directory>", file=sys.stderr)
        return 2
    if arousal.WAKE_DOOR:
        print("SAGE_WAKE_DOOR is set here: answering the door would knock on it again. Unset it for the "
              "being's own units.", file=sys.stderr)
        return 2
    print(json.dumps(arousal.answer_door(argv[0])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
