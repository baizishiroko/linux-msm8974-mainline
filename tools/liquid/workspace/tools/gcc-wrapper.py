#! /usr/bin/env python3
"""Python 3 port of the CAF 3.4 kernel's scripts/gcc-wrapper.py.

The original is python2-only, so it dies with a SyntaxError on any modern
distro and the whole build stops at `make scripts`. Behaviour is preserved:
gcc is invoked with the original argument vector, and any warning that is not
whitelisted aborts the build. Set KW_NO_WERROR=1 to downgrade that to a plain
pass-through (needed on gcc >= 10, which warns far more than the 2013
whitelist anticipates).
"""

import errno
import os
import re
import subprocess
import sys

allowed_warnings = {
    "return_address.c:62",
    "hci_conn.c:407",
    "cpufreq_interactive.c:804",
    "cpufreq_interactive.c:847",
    "ene_ub6250.c:2118",
}

warning_re = re.compile(r'''(.*/|)([^/]+\.[a-z]+:\d+):(\d+:)? warning:''')

strict = os.environ.get("KW_NO_WERROR", "") not in ("1", "true", "yes")


def interpret_warning(line, ofile):
    if not strict:
        return
    m = warning_re.match(line.rstrip("\n"))
    if m and m.group(2) not in allowed_warnings:
        print("error, forbidden warning:", m.group(2), file=sys.stderr)
        if ofile:
            try:
                os.remove(ofile)
            except OSError:
                pass
        sys.exit(1)


def run_gcc():
    args = sys.argv[1:]
    ofile = None
    try:
        ofile = args[args.index("-o") + 1]
    except (ValueError, IndexError):
        pass

    try:
        proc = subprocess.Popen(args, stderr=subprocess.PIPE)
        for line in proc.stderr:
            text = line.decode("utf-8", "replace")
            sys.stderr.write(text)
            interpret_warning(text, ofile)
        return proc.wait()
    except OSError as exc:
        if exc.errno == errno.ENOENT:
            print(args[0] + ":", exc.strerror, file=sys.stderr)
            print("Is your PATH set correctly?", file=sys.stderr)
        else:
            print(" ".join(args), str(exc), file=sys.stderr)
        return exc.errno or 1


if __name__ == "__main__":
    sys.exit(run_gcc())
