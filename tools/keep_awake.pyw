"""Block Windows idle sleep while a PrefetchLab run is alive (Windows, stdlib only).

    pythonw keep_awake.pyw --pid PID          until process PID exits
    pythonw keep_awake.pyw --while-file FILE  until FILE is deleted or the parent process exits

The request belongs to this process, so Windows drops it when the process ends. No power
setting is changed. The display may still turn off and the PC can still be locked. It does not
block manual sleep, closing the lid, hibernate, restarts, or sleep on battery (Modern Standby).
It never touches the run itself.
"""

import argparse
import os
import sys

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
SYNCHRONIZE = 0x00100000
WAIT_TIMEOUT = 0x102
POLL_MS = 2000


def keep_awake(pid: int, while_file: str | None = None) -> int:
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.OpenProcess.restype = wintypes.HANDLE
    k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k.WaitForSingleObject.restype = wintypes.DWORD
    k.SetThreadExecutionState.argtypes = [wintypes.DWORD]
    k.SetThreadExecutionState.restype = wintypes.DWORD
    handle = k.OpenProcess(SYNCHRONIZE, False, pid)
    if not handle:
        return 1
    if not k.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED):
        return 2
    while k.WaitForSingleObject(handle, POLL_MS) == WAIT_TIMEOUT:
        if while_file and not os.path.exists(while_file):
            break
    k.SetThreadExecutionState(ES_CONTINUOUS)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--pid", type=int)
    g.add_argument("--while-file")
    a = ap.parse_args()
    return keep_awake(a.pid or os.getppid(), a.while_file)


if __name__ == "__main__":
    sys.exit(main())
