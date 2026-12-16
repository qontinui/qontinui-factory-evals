"""PID 1 of the census's sandbox (`python -I sandbox_init.py CMD...`).

Under `unshare -p --fork` the first process is PID 1 of a new PID namespace,
and PID 1 behaves unlike any other process: a signal whose default action
would end it is ignored when sent from inside the namespace, and it inherits
every orphan, which a test runner does not reap. So the census runs this as
PID 1 and the test as its child: it is not PID 1, so it can signal itself,
its orphans are reaped here, and it starts with default signal dispositions
and without the locale variables Python's own start-up would have added. When the test exits, this
exits with the test's status, and the kernel ends every process left in the
namespace. Standard library only; run with -I so nothing in the test's tree
is imported.
"""

import json
import os
import signal
import sys

FORWARDED = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGQUIT, signal.SIGUSR1, signal.SIGUSR2)


def main(argv: list[str]) -> int:
    if not argv:
        print("sandbox_init: no command", file=sys.stderr)
        return 2
    child = os.fork()
    if child == 0:
        # Python starts with SIGPIPE and SIGXFSZ ignored, and an ignored signal
        # survives exec: put back the defaults any shell-started process has,
        # or a writer to a closed pipe that ignores EPIPE never ends.
        for sig in (signal.SIGPIPE, signal.SIGXFSZ):
            signal.signal(sig, signal.SIG_DFL)
        # Python's locale coercion (PEP 538) may have set or rewritten
        # LC_CTYPE: put back the test's own values, as the census passed them.
        for name, value in json.loads(os.environ.pop("SANDBOX_INIT_LOCALE", "{}")).items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        try:
            os.execvp(argv[0], argv)
        except OSError as exc:
            # Named the way Python names it, which the census reads as an
            # environment failure ("No such file or directory: 'cargo'").
            print(f"sandbox_init: {exc.strerror}: '{argv[0]}'", file=sys.stderr, flush=True)
            os._exit(127)
    for sig in FORWARDED:
        signal.signal(sig, lambda s, _f: os.kill(child, s))
    while True:
        try:
            pid, status = os.wait()
        except ChildProcessError:
            return 1
        if pid == child:
            code = os.waitstatus_to_exitcode(status)
            return code if code >= 0 else 128 - code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
