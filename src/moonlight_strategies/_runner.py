"""Child-process entry point for the replay. Not part of the public interface.

The checker starts this in a separate Python process with a timeout, so a strategy that
loops forever, crashes the interpreter or eats memory can't hang or kill the checker.

Inside the process a runtime guard (a Python audit hook) blocks, while strategy code is
running, file writes, file reads outside the Python installation, network access and
starting programs. Every blocked attempt is reported, even when the strategy catches the
error.

Protocol: the configuration arrives as JSON on stdin; the result is written to stdout as
one line starting with RESULT_MARKER.
"""

from __future__ import annotations

import io
import json
import os
import sys
import types

RESULT_MARKER = "@@MOONLIGHT_REPLAY_RESULT@@"

_ACTIVE = False
_IN_HOOK = False
_BLOCKED: list[tuple[str, str]] = []
_READ_ROOTS: tuple[str, ...] = ()

_BLOCK_EVENTS = {
    "socket.connect": "connect to the network", "socket.bind": "open a network port",
    "socket.getaddrinfo": "look up a network address", "socket.gethostbyname": "look up a network address",
    "socket.gethostbyaddr": "look up a network address", "socket.sendto": "send over the network",
    "socket.__new__": "open a network socket", "urllib.Request": "open a web address",
    "http.client.connect": "connect to a web server", "ftplib.connect": "connect to a server",
    "smtplib.connect": "connect to a mail server", "poplib.connect": "connect to a mail server",
    "imaplib.open": "connect to a mail server", "nntplib.connect": "connect to a server",
    "webbrowser.open": "open a web browser", "subprocess.Popen": "start another program",
    "os.system": "start another program", "os.posix_spawn": "start another program",
    "os.spawn": "start another program", "os.exec": "start another program", "os.fork": "start another process",
    "os.forkpty": "start another process", "os.kill": "signal another process", "os.startfile": "open a file",
    "os.remove": "delete a file", "os.rename": "rename a file", "os.rmdir": "delete a folder",
    "os.mkdir": "create a folder", "os.chmod": "change a file", "os.chown": "change a file",
    "os.truncate": "change a file", "os.link": "create a file link", "os.symlink": "create a file link",
    "os.chdir": "change folder", "os.utime": "change a file", "shutil.copyfile": "copy a file",
    "shutil.copytree": "copy files", "shutil.rmtree": "delete files", "shutil.move": "move a file",
    "shutil.make_archive": "write an archive", "shutil.unpack_archive": "unpack an archive",
    "ctypes.dlopen": "load native code", "sqlite3.connect": "open a database file",
    "pathlib.Path.glob": "list files", "pathlib.Path.rglob": "list files", "glob.glob": "list files",
}
_PATH_EVENTS = {"os.listdir", "os.scandir"}  # allowed inside the Python installation (imports use them)


def _under_roots(path: object) -> bool:
    if isinstance(path, int):
        return True
    try:
        p = os.fsdecode(os.fspath(path))  # type: ignore[arg-type]
    except TypeError:
        return False
    p = os.path.normpath(os.path.abspath(p))
    return any(p == r or p.startswith(r + os.sep) for r in _READ_ROOTS)


def _hook(event: str, args: tuple) -> None:
    global _IN_HOOK
    if not _ACTIVE or _IN_HOOK:
        return
    _IN_HOOK = True
    try:
        what = None
        if event == "open":
            path, mode, flags = (list(args) + [None, None, None])[:3]
            writing = False
            if isinstance(mode, str):
                writing = any(c in mode for c in "wax+")
            elif isinstance(flags, int):
                writing = bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC))
            if writing:
                what = f"write the file {path}"
            elif not _under_roots(path):
                what = f"read the file {path}"
        elif event in _PATH_EVENTS:
            if not _under_roots(args[0] if args else "."):
                what = f"list the folder {args[0] if args else '.'}"
        elif event in _BLOCK_EVENTS or event.startswith(("os.exec", "os.spawn")):
            what = _BLOCK_EVENTS.get(event, "start another program")
        if what:
            _BLOCKED.append((event, what))
            raise PermissionError(f"Moonlight strategies can't {what}.")
    finally:
        _IN_HOOK = False


def _guarded(fn):
    global _ACTIVE
    real_stdout = sys.stdout
    sys.stdout = _CAPTURE
    _ACTIVE = True
    try:
        return fn()
    finally:
        _ACTIVE = False
        sys.stdout = real_stdout


class _Capped(io.StringIO):
    def write(self, s: str) -> int:
        if self.tell() < 20000:
            return super().write(s)
        return len(s)


_CAPTURE = _Capped()


def _install_guard(extra_roots: list[str]) -> None:
    global _READ_ROOTS
    roots = {sys.prefix, sys.base_prefix, sys.exec_prefix, sys.base_exec_prefix, *extra_roots,
             "/usr/share/zoneinfo", "/usr/lib/locale", "/usr/share/locale", "/etc/localtime", "/dev/urandom",
             "/proc/self", "/sys/devices/system/cpu"}
    for p in sys.path:
        if p and os.path.isdir(p):
            roots.add(p)
    _READ_ROOTS = tuple(sorted({os.path.normpath(os.path.abspath(r)) for r in roots if r}))
    sys.addaudithook(_hook)


def _limit_resources(timeout: float) -> None:
    try:
        import resource

        gb4 = 4 * 1024 ** 3
        resource.setrlimit(resource.RLIMIT_AS, (gb4, gb4))
        cpu = int(timeout) + 5
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 5))
    except (ImportError, ValueError, OSError):
        pass


def main() -> int:
    cfg = json.loads(sys.stdin.read())
    path: str = cfg["path"]
    _limit_resources(float(cfg.get("timeout", 60)))
    from moonlight_strategies.interface import Cancel, Flatten, Order
    from moonlight_strategies.messages import Problem
    from moonlight_strategies.replay import RunConfig, run_one
    from moonlight_strategies.sample_bars import generate

    with open(path, encoding="utf-8") as fh:
        src = fh.read()
    out: dict = {"runs": [], "problems": [], "missing": None, "printed": ""}
    for mod in ("numpy", "pandas"):
        if mod in cfg.get("preload", []):
            try:
                __import__(mod)
            except ImportError:
                out["missing"] = mod
                _emit(out)
                return 0
    code = compile(src, path, "exec")
    src_lines = src.splitlines()
    bars = generate(cfg["symbol"], cfg["timeframe"])
    pkg_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _install_guard([pkg_root])

    def load_module():
        sys.modules.pop("moonlight_strategy", None)
        module = types.ModuleType("moonlight_strategy")
        module.__dict__.update({"Order": Order, "Flatten": Flatten, "Cancel": Cancel})
        sys.modules["moonlight_strategy"] = module
        exec(code, module.__dict__)  # noqa: S102 - running the trader's strategy is the point
        return module

    sims = {}
    for run in cfg["runs"]:
        rc = RunConfig(**run)
        sim = run_one(rc, bars, load_module, path, src_lines, _guarded)
        sims[rc.label] = sim
        out["runs"].append({
            "label": rc.label, "hidden": rc.label.startswith("_"), "counts": sim.counts, "events": sim.events,
            "crashed": sim.crashed, "restart_index": sim.restart_index,
            "restart_at": (bars[sim.restart_index].bar.ts.strftime("%Y-%m-%d %H:%M UTC")
                           if sim.restart_index is not None and sim.restart_index < len(bars) else None),
            "signatures": [[i, list(s)] for i, s in sim.sent_signatures],
            "bars": len(bars),
        })
        for p in sim.problems:
            if not any(q["check"] == p.check and q["message"] == p.message for q in out["problems"]):
                out["problems"].append(p.to_dict())
    seen = set()
    for _event, what in _BLOCKED:
        if what in seen:
            continue
        seen.add(what)
        out["problems"].append(Problem(
            check="io", message=f"While running, the file tried to {what}. A strategy may not read or write files, "
            "use the network or start programs.",
            paste="Rewrite my Moonlight strategy so it doesn't read or write files, use the network or start other "
            "programs. It should only use the bars and ctx Moonlight hands it, and keep anything that must survive "
            "a restart in ctx.state.").to_dict())
    out["printed"] = _CAPTURE.getvalue()[:2000]
    _emit(out)
    return 0


def _emit(out: dict) -> None:
    data = (RESULT_MARKER + json.dumps(out, default=str) + "\n").encode("utf-8")
    fd = sys.__stdout__.fileno()
    while data:
        n = os.write(fd, data)
        data = data[n:]


if __name__ == "__main__":
    raise SystemExit(main())
