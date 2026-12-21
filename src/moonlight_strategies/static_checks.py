"""Static checks: read the strategy file without running it.

Everything here works on the source text and its syntax tree. Nothing is imported or
executed. The replay (``replay.py``, run in a separate process) covers what only shows
up when the file runs.
"""

from __future__ import annotations

import ast
import re
import sys
from dataclasses import dataclass, field

from .interface import BAR_FIELDS, CTX_FIELDS, ORDER_TYPES, SIDES
from .messages import ALLOWED_IMPORTS, Problem, at, import_fix
from .sample_bars import parse_timeframe

ORDER_PARAMS = ("side", "qty", "type", "price", "stop_loss_ticks", "take_profit_ticks", "tag", "reason")
INTERFACE_EXPORTS = {"Order", "Flatten", "Cancel", "Bar", "Working", "Context"}
ALLOWED_THIRD_PARTY = {"numpy", "pandas"}

# Standard-library modules a strategy may not use, and why.
NETWORK_MODULES = {
    "socket", "_socket", "ssl", "_ssl", "http", "urllib", "ftplib", "smtplib", "poplib", "imaplib",
    "nntplib", "telnetlib", "xmlrpc", "socketserver", "webbrowser", "wsgiref", "asyncio.streams",
}
PROCESS_MODULES = {"subprocess", "_posixsubprocess", "multiprocessing", "concurrent", "pty", "ctypes", "_ctypes"}
FILE_MODULES = {"shutil", "tempfile", "glob", "sqlite3", "_sqlite3", "shelve", "dbm", "fileinput", "mmap"}

OS_FILE_CALLS = {
    "remove", "unlink", "rmdir", "removedirs", "mkdir", "makedirs", "rename", "renames", "replace",
    "listdir", "scandir", "walk", "open", "fdopen", "chmod", "chown", "link", "symlink", "truncate",
    "chdir", "mkfifo", "utime", "stat", "lstat", "access",
}
OS_PATH_READS = {"exists", "isfile", "isdir", "getsize", "getmtime", "getctime", "lexists", "islink"}
OS_PROCESS_CALLS = {"system", "popen", "fork", "forkpty", "kill", "killpg", "startfile", "posix_spawn", "posix_spawnp"}
PATH_METHODS = {"write_text", "write_bytes", "read_text", "read_bytes", "touch", "unlink", "mkdir",
                "rmdir", "iterdir", "glob", "rglob", "open"}
PANDAS_READ = {
    "read_csv", "read_excel", "read_json", "read_parquet", "read_pickle", "read_sql", "read_sql_query",
    "read_sql_table", "read_html", "read_table", "read_fwf", "read_hdf", "read_feather", "read_orc",
    "read_sas", "read_spss", "read_stata", "read_xml", "read_clipboard",
}
PANDAS_WRITE_ALWAYS = {"to_excel", "to_parquet", "to_pickle", "to_hdf", "to_feather", "to_sql",
                       "to_stata", "to_clipboard", "to_orc"}
PANDAS_WRITE_WITH_PATH = {"to_csv", "to_json", "to_html", "to_markdown", "to_latex", "to_xml"}
NUMPY_FILE = {"load", "save", "savez", "savez_compressed", "savetxt", "loadtxt", "genfromtxt",
              "fromfile", "memmap", "fromregex"}
ORDER_SENDING = {"place_order", "submit_order", "send_order", "create_order", "new_order", "placeOrder",
                 "submitOrder", "route_order"}
MUTATING_METHODS = {"append", "extend", "insert", "pop", "update", "add", "clear", "setdefault",
                    "remove", "discard", "appendleft", "popleft", "extendleft", "popitem", "sort", "reverse"}
MUTABLE_FACTORIES = {"list", "dict", "set", "defaultdict", "OrderedDict", "Counter", "deque",
                     "DataFrame", "Series", "array", "SimpleNamespace"}

OLDER_FORMAT_NAMES = {"MarketOrder", "LimitOrder", "StopOrder", "StopLimitOrder", "BracketOrder"}
OLDER_FORMAT_FUNCS = {"on_bar_close", "on_bar_closed", "on_candle", "on_tick"}
TIME_HINT_ATTRS = {"timestamp", "time", "datetime", "date", "dt", "t", "start", "end"}

# Broker, prop firm and platform names a strategy must not contain.
# (display name, regex). Short or common words are matched case-sensitively with letter
# boundaries so "amp" in "example" or "apex of the swing" does not count.
_NOT_LETTER_BEFORE, _NOT_LETTER_AFTER = r"(?<![A-Za-z])", r"(?![A-Za-z])"
_SEP = r"[\s_\-.]*"
FIRM_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (name, re.compile(rx)) for name, rx in [
        ("tastytrade", rf"(?i:tasty{_SEP}(?:trade|works))"),
        ("Lucid", rf"{_NOT_LETTER_BEFORE}(?:Lucid|LUCID){_NOT_LETTER_AFTER}|(?i:lucid{_SEP}(?:trading|funded|flex|pro{_NOT_LETTER_AFTER}|direct))"),
        ("Tradeify", r"(?i:tradeify)"),
        ("AMP", rf"{_NOT_LETTER_BEFORE}AMP{_NOT_LETTER_AFTER}|(?i:amp{_SEP}(?:futures|global|clearing))"),
        ("Topstep", r"(?i:top{_SEP}step)".replace("{_SEP}", _SEP)),
        ("Apex", rf"{_NOT_LETTER_BEFORE}(?:Apex|APEX){_NOT_LETTER_AFTER}|(?i:apex{_SEP}(?:trader|funding))"),
        ("MyFundedFutures", rf"(?i:my{_SEP}funded{_SEP}futures|{_NOT_LETTER_BEFORE}mffu{_NOT_LETTER_AFTER})"),
        ("FundedNext", rf"(?i:funded{_SEP}next)"),
        ("Bulenox", r"(?i:bulenox)"),
        ("Take Profit Trader", rf"(?i:take{_SEP}profit{_SEP}trader)"),
        ("Elite Trader Funding", rf"(?i:elite{_SEP}trader{_SEP}funding)"),
        ("Earn2Trade", rf"(?i:earn{_SEP}2{_SEP}trade)"),
        ("Alpha Futures", rf"(?i:alpha{_SEP}futures)"),
        ("Leeloo", r"(?i:leeloo)"),
        ("Phidias", r"(?i:phidias)"),
        ("Rithmic", r"(?i:rithmic)"),
        ("Tradovate", r"(?i:tradovate)"),
        ("NinjaTrader", rf"(?i:ninja{_SEP}trader)"),
        ("ProjectX", rf"(?i:project{_SEP}x){_NOT_LETTER_AFTER}"),
        ("Interactive Brokers", rf"(?i:interactive{_SEP}brokers|{_NOT_LETTER_BEFORE}ibkr{_NOT_LETTER_AFTER})"),
        ("CQG", rf"(?i:{_NOT_LETTER_BEFORE}cqg{_NOT_LETTER_AFTER})"),
        ("TradeStation", rf"(?i:trade{_SEP}station)"),
        ("Schwab", r"(?i:schwab|thinkorswim|ameritrade)"),
        ("Optimus Futures", rf"(?i:optimus{_SEP}futures)"),
        ("Ironbeam", r"(?i:ironbeam)"),
        ("StoneX", rf"(?i:stone{_SEP}x){_NOT_LETTER_AFTER}"),
        ("Tradier", r"(?i:tradier)"),
        ("Alpaca", r"(?i:alpaca)"),
        ("Webull", r"(?i:webull)"),
        ("Robinhood", r"(?i:robinhood)"),
        ("E*TRADE", rf"(?i:{_NOT_LETTER_BEFORE}e\*?trade{_NOT_LETTER_AFTER})"),
    ]
]
VENUE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (name, re.compile(rx)) for name, rx in [
        ("CME", rf"{_NOT_LETTER_BEFORE}CME{_NOT_LETTER_AFTER}"),
        ("CBOT", rf"{_NOT_LETTER_BEFORE}CBOT{_NOT_LETTER_AFTER}"),
        ("NYMEX", rf"(?i:{_NOT_LETTER_BEFORE}nymex{_NOT_LETTER_AFTER})"),
        ("COMEX", rf"{_NOT_LETTER_BEFORE}COMEX{_NOT_LETTER_AFTER}"),
        ("Globex", rf"(?i:{_NOT_LETTER_BEFORE}globex{_NOT_LETTER_AFTER})"),
        ("Eurex", rf"(?i:{_NOT_LETTER_BEFORE}eurex{_NOT_LETTER_AFTER})"),
    ]
]
ACCOUNT_VAR = re.compile(r"(?i)^(account|acct|account_?id|account_?number|account_?name|account_?no)$")


@dataclass
class StaticResult:
    problems: list[Problem] = field(default_factory=list)
    name: str | None = None
    symbol: str | None = None
    timeframe: str | None = None
    can_replay: bool = True
    uses_numpy: bool = False
    uses_pandas: bool = False
    older_format: bool = False
    parsed: bool = False  # True once the source parsed and the static checks ran

    def add(self, check: str, message: str, paste: str, line: int | None = None, *,
            warning: bool = False, older: bool = False) -> None:
        for p in self.problems:  # one block per problem
            if p.check == check and p.message == message:
                return
        self.problems.append(Problem(check=check, message=message, paste=paste, line=line,
                                     warning=warning, older_format=older))
        if older:
            self.older_format = True


def _const(node: ast.AST | None):
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)) and \
            isinstance(node.operand, ast.Constant) and isinstance(node.operand.value, (int, float)) and \
            not isinstance(node.operand.value, bool):
        return -node.operand.value if isinstance(node.op, ast.USub) else node.operand.value
    return node.value if isinstance(node, ast.Constant) else _MISSING


_MISSING = object()


def _dotted(node: ast.AST) -> str | None:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def _root_name(node: ast.AST) -> str | None:
    while isinstance(node, (ast.Attribute, ast.Subscript)):
        node = node.value
    return node.id if isinstance(node, ast.Name) else None


def _params(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    return [a.arg for a in fn.args.posonlyargs + fn.args.args]


def check_source(src: str, filename: str = "strategy.py") -> StaticResult:
    r = StaticResult()
    try:
        tree = ast.parse(src, filename=filename)
    except SyntaxError as e:
        line = e.lineno
        r.add("file", f"{at(line)} has a Python syntax error: {e.msg}.",
              f"Line {line} of my Moonlight strategy has a Python syntax error ({e.msg}). Fix it and give me "
              "the whole file again.", line)
        r.can_replay = False
        return r
    r.parsed = True
    _Checker(src, tree, r).run()
    return r


class _Checker:
    def __init__(self, src: str, tree: ast.Module, r: StaticResult) -> None:
        self.src, self.tree, self.r = src, tree, r
        self.lines = src.splitlines()
        self.aliases: dict[str, str] = {}  # local name -> module path
        self.top_funcs: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
        self.defined_names: set[str] = set()
        self.interface_names: set[str] = {"Order", "Flatten", "Cancel"}
        self.module_vars: dict[str, ast.AST] = {}

    # -- driver ---------------------------------------------------------------------
    def run(self) -> None:
        self.collect_top_level()
        self.check_declarations()
        self.check_functions()
        self.check_imports()
        self.check_calls()
        self.check_names()
        self.check_fields()
        self.check_actions()
        self.check_state()
        self.check_older_format()
        failing = {p.check for p in self.r.problems if not p.warning}
        if failing & {"file", "functions", "imports", "io"}:
            self.r.can_replay = False

    def collect_top_level(self) -> None:
        for node in ast.walk(self.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self.defined_names.add(node.name)
        for node in self.tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.top_funcs[node.name] = node
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for t in targets:
                    for n in ast.walk(t):
                        if isinstance(n, ast.Name):
                            self.module_vars.setdefault(n.id, node)
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    self.aliases[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                for a in node.names:
                    self.aliases[a.asname or a.name] = f"{node.module}.{a.name}"
                    if node.module.split(".")[0] == "moonlight_strategies" and a.name in INTERFACE_EXPORTS:
                        self.interface_names.add(a.asname or a.name)

    def resolve(self, node: ast.AST) -> str | None:
        """Dotted name with import aliases expanded: np.load -> numpy.load."""
        d = _dotted(node)
        if not d:
            return None
        head, _, rest = d.partition(".")
        if head in self.aliases:
            return self.aliases[head] + ("." + rest if rest else "")
        return d

    # -- declarations ---------------------------------------------------------------
    def check_declarations(self) -> None:
        for decl in ("NAME", "SYMBOL", "TIMEFRAME"):
            node = None
            for stmt in self.tree.body:
                if isinstance(stmt, ast.Assign) and any(isinstance(t, ast.Name) and t.id == decl for t in stmt.targets):
                    node, value = stmt, stmt.value
                    break
                if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.target.id == decl:
                    node, value = stmt, stmt.value
                    break
            example = {"NAME": '"Opening range breakout"', "SYMBOL": '"MNQ"', "TIMEFRAME": '"1m"'}[decl]
            if node is None:
                self.r.add("declarations", f"The file doesn't declare {decl} at the top.",
                           f"Add {decl} = {example} at the top of my Moonlight strategy (module level, plain text), "
                           "with the right value for this strategy.")
                continue
            v = _const(value)
            if not isinstance(v, str):
                self.r.add("declarations", f"Line {node.lineno} sets {decl} to something that isn't plain text.",
                           f"Set {decl} in my Moonlight strategy to a plain text value, like {decl} = {example}.",
                           node.lineno)
                continue
            if not v.strip():
                self.r.add("declarations", f"Line {node.lineno} declares {decl} as empty text.",
                           f"Give {decl} a value in my Moonlight strategy, like {decl} = {example}.", node.lineno)
                continue
            setattr(self.r, decl.lower(), v.strip())
            if decl == "TIMEFRAME" and parse_timeframe(v) is None:
                self.r.add("declarations",
                           f'Line {node.lineno} declares TIMEFRAME = "{v}", which this checker doesn\'t recognise as a '
                           'bar size (like "1m", "5m", "15m", "1h"). The replay used 1-minute bars.',
                           'Write TIMEFRAME in my Moonlight strategy as a bar size like "1m", "5m" or "1h".',
                           node.lineno, warning=True)

    # -- functions ------------------------------------------------------------------
    def check_functions(self) -> None:
        on_bar = self.top_funcs.get("on_bar")
        if on_bar is None:
            nested = [n for n in ast.walk(self.tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                      and n.name in ("on_bar", "on_bar_close")]
            where = nested[0].lineno if nested else None
            if where:
                msg = (f"Line {where} defines {nested[0].name} inside a class or another function. "
                       "Moonlight calls a module-level on_bar(bar, ctx).")
            else:
                msg = "The file has no on_bar(bar, ctx) function."
            self.r.add("functions", msg,
                       "Give my Moonlight strategy a module-level function def on_bar(bar, ctx): that Moonlight calls "
                       "once per closed bar and that returns None, an Order, Flatten or Cancel, or a list of them.",
                       where)
        else:
            self._check_signature(on_bar, ["bar", "ctx"])
        for name in ("on_start", "on_stop"):
            fn = self.top_funcs.get(name)
            if fn is not None:
                self._check_signature(fn, ["ctx"])

    def _check_signature(self, fn: ast.FunctionDef | ast.AsyncFunctionDef, expected: list[str]) -> None:
        sig = f"{fn.name}({', '.join(expected)})"
        if isinstance(fn, ast.AsyncFunctionDef):
            self.r.add("functions", f"Line {fn.lineno} defines {fn.name} with async def. Moonlight calls a plain {sig}.",
                       f"Make {fn.name} in my Moonlight strategy a plain function: def {sig}:", fn.lineno)
            return
        params = _params(fn)
        a = fn.args
        if params and params[0] == "self":
            self.r.add("functions", f"Line {fn.lineno} defines {fn.name} with self, like a class method. "
                       f"Moonlight calls a module-level {sig}.",
                       f"Rewrite my strategy without a class: a module-level def {sig}: function.", fn.lineno,
                       older=True)
            return
        if len(params) != len(expected) or a.vararg or a.kwarg or a.kwonlyargs:
            self.r.add("functions", f"Line {fn.lineno} defines {fn.name}({', '.join(params)}); Moonlight calls "
                       f"{sig} with exactly {len(expected)} argument{'s' if len(expected) > 1 else ''}.",
                       f"Change the definition to def {sig}: in my Moonlight strategy.", fn.lineno)
        for node in ast.walk(fn):
            if isinstance(node, (ast.Yield, ast.YieldFrom)) and fn.name == "on_bar":
                self.r.add("functions", f"Line {node.lineno} uses yield in on_bar. on_bar must return its actions, "
                           "not yield them.",
                           "Change on_bar in my Moonlight strategy to return None, one action or a list of actions "
                           "instead of using yield.", node.lineno)

    # -- imports --------------------------------------------------------------------
    def check_imports(self) -> None:
        seen: set[str] = set()
        for node in ast.walk(self.tree):
            mods: list[tuple[str, list[str] | None]] = []
            if isinstance(node, ast.Import):
                mods = [(a.name, None) for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    self.r.add("imports", f"Line {node.lineno} imports from another file next to this one "
                               "(a relative import). A Moonlight strategy is one file.",
                               "Put everything my Moonlight strategy needs into one file, without importing my "
                               "other files.", node.lineno)
                    continue
                mods = [(node.module or "", [a.name for a in node.names])]
            elif isinstance(node, ast.Call):
                fn = self.resolve(node.func)
                if fn in ("__import__", "importlib.import_module"):
                    arg = _const(node.args[0]) if node.args else _MISSING
                    if isinstance(arg, str):
                        mods = [(arg, None)]
                    else:
                        self.r.add("imports", f"Line {node.lineno} loads a module by name while running, so the "
                                   "checker can't tell what it loads.",
                                   "Import every module my Moonlight strategy needs with a plain import at the top "
                                   "of the file.", node.lineno)
            for mod, names in mods:
                self._classify_import(mod, names, node.lineno, seen)

    def _classify_import(self, mod: str, names: list[str] | None, line: int, seen: set[str]) -> None:
        top = mod.split(".")[0]
        if top in ("numpy", "pandas"):
            setattr(self.r, f"uses_{top}", True)
            return
        if top == "moonlight_strategies":
            bad = [n for n in (names or []) if n not in INTERFACE_EXPORTS]
            if bad:
                self.r.add("imports", f"Line {line} imports {', '.join(bad)} from moonlight_strategies. Only the "
                           "interface (Order, Flatten, Cancel) belongs in a strategy; the rest is the checker kit.",
                           "Remove that import from my Moonlight strategy. Order, Flatten and Cancel are provided "
                           "by Moonlight without an import.", line)
            else:
                self.r.add("imports", f"Line {line} imports from moonlight_strategies. That works, but Moonlight "
                           "provides Order, Flatten and Cancel without an import, so the line isn't needed.",
                           "Optional: remove the moonlight_strategies import line from my strategy; Moonlight "
                           "provides Order, Flatten and Cancel itself.", line, warning=True)
            return
        key = top
        if mod in NETWORK_MODULES or top in NETWORK_MODULES:
            if key not in seen:
                seen.add(key)
                self.r.add("io", f"Line {line} imports {mod}, which is for network access. A strategy makes no "
                           "network calls.",
                           f"Rewrite my Moonlight strategy without {mod} and without any network access. It should "
                           "only use the bars and ctx Moonlight hands it.", line)
            return
        if top in PROCESS_MODULES:
            if key not in seen:
                seen.add(key)
                self.r.add("io", f"Line {line} imports {mod}, which starts other programs or processes. A strategy "
                           "only decides what to trade and when.",
                           f"Rewrite my Moonlight strategy without {mod}. Keep all the logic inside on_bar.", line)
            return
        if top in FILE_MODULES:
            if key not in seen:
                seen.add(key)
                self.r.add("io", f"Line {line} imports {mod}, which works with files or databases on disk. A "
                           "strategy may not read or write files.",
                           f"Rewrite my Moonlight strategy without {mod} and without reading or writing files. Keep "
                           "anything that must survive a restart in ctx.state.", line)
            return
        if top in sys.stdlib_module_names:
            if top in ("threading", "asyncio", "_thread"):
                self.r.add("io", f"Line {line} imports {top}. Moonlight calls on_bar once per closed bar, never "
                           "concurrently; threads or async tasks may keep running outside those calls.",
                           f"Rewrite my Moonlight strategy without {top}; do all the work inside on_bar and return "
                           "quickly.", line, warning=True)
            return
        if key in seen:
            return
        seen.add(key)
        self.r.add("imports", f"Line {line} imports {top}, which Moonlight doesn't include. {ALLOWED_IMPORTS}",
                   import_fix(top), line)

    # -- files, network, processes, broker calls ----------------------------------------
    def check_calls(self) -> None:
        warned: set[str] = set()
        for node in ast.walk(self.tree):
            if not isinstance(node, ast.Call):
                continue
            line = node.lineno
            f = node.func
            name = f.id if isinstance(f, ast.Name) else None
            attr = f.attr if isinstance(f, ast.Attribute) else None
            full = self.resolve(f) or ""
            file_msg = ("Rewrite my Moonlight strategy so it doesn't read or write files. Put fixed values in the "
                        "file as constants, and keep anything that must survive a restart in ctx.state.")
            if name == "open" and "open" not in self.defined_names:
                self.r.add("io", f"Line {line} opens a file. A strategy may not read or write files.", file_msg, line)
            elif name == "input":
                self.r.add("io", f"Line {line} calls input(), which waits for someone to type. Nobody types to a "
                           "running strategy.", "Remove input() from my Moonlight strategy; put the value in the "
                           "file as a constant.", line)
            elif name in ORDER_SENDING and name not in self.defined_names or (attr in ORDER_SENDING and
                                                                              attr not in self.defined_names):
                self.r.add("io", f"Line {line} calls {name or attr}, which looks like placing an order directly. "
                           "A strategy never places orders itself; it returns Order(...) and Moonlight places it.",
                           "Rewrite my Moonlight strategy so on_bar returns Order(...) actions instead of placing "
                           "orders through a broker or client.", line)
            elif full.startswith("os.path.") and full.split(".")[-1] in OS_PATH_READS:
                self.r.add("io", f"Line {line} checks files on disk ({full}). A strategy may not read or write files.",
                           file_msg, line)
            elif full.startswith("os.") and full.count(".") == 1 and (
                    full[3:] in OS_PROCESS_CALLS or full[3:].startswith(("exec", "spawn"))):
                self.r.add("io", f"Line {line} calls {full}, which runs another program. A strategy only decides "
                           "what to trade and when.", "Remove the call to another program from my Moonlight "
                           "strategy; keep all the logic inside the file.", line)
            elif full.startswith("os.") and full.count(".") == 1 and full[3:] in OS_FILE_CALLS:
                self.r.add("io", f"Line {line} calls {full}, which works with files on disk. A strategy may not "
                           "read or write files.", file_msg, line)
            elif full.startswith(("os.getenv", "os.environ")) or full == "os.getenv":
                self.r.add("io", f"Line {line} reads environment variables. Moonlight passes a strategy nothing "
                           "that way, and a strategy never handles credentials.",
                           "Remove environment variables from my Moonlight strategy; put settings in the file as "
                           "constants.", line, warning=True)
            elif attr in PANDAS_READ and (full.startswith("pandas.") or self._is_pandas_like(f)):
                self.r.add("io", f"Line {line} calls {attr}, which reads a file or a web address. A strategy gets "
                           "its data only from the bars Moonlight hands it.", file_msg, line)
            elif attr in PANDAS_WRITE_ALWAYS or (attr in PANDAS_WRITE_WITH_PATH and (
                    node.args or any(k.arg in ("path_or_buf", "buf") for k in node.keywords))):
                self.r.add("io", f"Line {line} calls {attr}, which writes a file. A strategy may not read or "
                           "write files.", file_msg, line)
            elif full.startswith("numpy.") and full.split(".")[-1] in NUMPY_FILE or attr == "tofile":
                self.r.add("io", f"Line {line} calls {full or attr}, which reads or writes a file. A strategy may "
                           "not read or write files.", file_msg, line)
            elif attr in ("FileHandler", "RotatingFileHandler", "TimedRotatingFileHandler", "WatchedFileHandler") or (
                    full == "logging.basicConfig" and any(k.arg == "filename" for k in node.keywords)):
                self.r.add("io", f"Line {line} logs to a file. A strategy may not write files; use ctx.log(...) "
                           "for the trader's log.", "Replace file logging in my Moonlight strategy with ctx.log(...).",
                           line)
            elif attr in PATH_METHODS and not (attr == "open" and self._looks_like_bar(f)):
                self.r.add("io", f"Line {line} calls .{attr}(), which works with files on disk. A strategy may "
                           "not read or write files.", file_msg, line)
            elif name in ("exec", "eval", "compile") and name not in self.defined_names:
                self.r.add("io", f"Line {line} uses {name}(), so the checker can't see what that code does.",
                           f"Rewrite my Moonlight strategy without {name}(); write the logic out as plain code.",
                           line, warning=True)
            elif name == "print" and "print" not in warned:
                warned.add("print")
                self.r.add("io", f"Line {line} uses print(). Output from print may not reach the trader; "
                           "ctx.log(...) writes to the trader's log.",
                           "In my Moonlight strategy, replace print(...) with ctx.log(...).", line, warning=True)
            elif full in ("time.sleep",) and "sleep" not in warned:
                warned.add("sleep")
                self.r.add("io", f"Line {line} calls time.sleep. on_bar should return quickly; sleeping delays "
                           "every bar.", "Remove time.sleep from my Moonlight strategy; on_bar is called once per "
                           "closed bar, so it never needs to wait.", line, warning=True)
            elif (full.endswith((".now", ".utcnow", ".today")) and "datetime" in full or full == "time.time") \
                    and "clock" not in warned:
                warned.add("clock")
                self.r.add("io", f"Line {line} reads the computer's clock ({full}). During warm-up bars the clock "
                           "is not the bar's time, so time rules can go wrong. Use bar.ts (UTC) or ctx.local_time.",
                           "In my Moonlight strategy, use bar.ts or ctx.local_time instead of reading the "
                           "computer's clock.", line, warning=True)

    def _is_pandas_like(self, f: ast.Attribute) -> bool:
        root = _root_name(f)
        return bool(root) and self.aliases.get(root, "").startswith("pandas")

    def _looks_like_bar(self, f: ast.Attribute) -> bool:
        return isinstance(f.value, ast.Name) and f.value.id in ("bar", "b")

    # -- names of firms, brokers, accounts ------------------------------------------------
    def check_names(self) -> None:
        found: dict[str, list[int]] = {}
        venues: dict[str, list[int]] = {}
        for i, text in enumerate(self.lines, start=1):
            for name, rx in FIRM_PATTERNS:
                if rx.search(text):
                    found.setdefault(name, []).append(i)
            for name, rx in VENUE_PATTERNS:
                if rx.search(text):
                    venues.setdefault(name, []).append(i)
        for name, lines in found.items():
            more = f" (also line{'s' if len(lines) > 2 else ''} {', '.join(map(str, lines[1:]))})" if len(lines) > 1 else ""
            self.r.add("names", f"Line {lines[0]} names {name}{more}. A strategy file must not name an account, "
                       "broker or prop firm.",
                       f"Remove every mention of {name} from my Moonlight strategy, including comments and text. "
                       "Keep the trading logic the same; Moonlight applies the firm's or broker's rules itself.",
                       lines[0])
        for name, lines in venues.items():
            self.r.add("names", f"Line {lines[0]} names the venue {name}. The contract asks strategies not to name "
                       "a venue; the instrument is SYMBOL.",
                       f"Remove the mention of {name} from my Moonlight strategy; SYMBOL is enough.", lines[0],
                       warning=True)
        for node in ast.walk(self.tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for t in targets:
                    tname = t.id if isinstance(t, ast.Name) else t.attr if isinstance(t, ast.Attribute) else None
                    if tname and ACCOUNT_VAR.match(tname) and isinstance(_const(node.value), (str, int)) \
                            and _const(node.value) not in ("", None):
                        self.r.add("names", f"Line {node.lineno} names an account ({tname}). A strategy never "
                                   "names an account; Moonlight runs it in the slot it is applied to.",
                                   f"Remove {tname} and any account name or number from my Moonlight strategy.",
                                   node.lineno)

    # -- bar and ctx fields -------------------------------------------------------------
    def check_fields(self) -> None:
        for fn in ast.walk(self.tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            params = _params(fn)
            bar_names, ctx_names = set(), set()
            if fn.name == "on_bar" and len(params) >= 2 and params[0] != "self":
                bar_names, ctx_names = {params[0]}, {params[1]}
            elif fn.name in ("on_start", "on_stop") and params and params[0] != "self":
                ctx_names = {params[0]}
            else:
                ctx_names = {p for p in params if p == "ctx"}
                bar_names = {p for p in params if p == "bar"}
            for node in ast.walk(fn):
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                    obj, a = node.value.id, node.attr
                    if obj in ctx_names:
                        self._ctx_attr(node, a)
                    elif obj in bar_names and a not in BAR_FIELDS and not a.startswith("__"):
                        hint = " For the bar's time use bar.ts (UTC)." if a in TIME_HINT_ATTRS else ""
                        self.r.add("fields", f"Line {node.lineno} uses bar.{a}, which Moonlight doesn't provide. "
                                   f"Bars have symbol, ts (UTC), open, high, low, close and volume.{hint}",
                                   f"In my Moonlight strategy, replace bar.{a} with one of the bar fields Moonlight "
                                   "provides: bar.symbol, bar.ts, bar.open, bar.high, bar.low, bar.close, bar.volume.",
                                   node.lineno)
                elif isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and \
                        node.value.id in bar_names and isinstance(node.ctx, ast.Load):
                    self.r.add("fields", f"Line {node.lineno} reads the bar like a dictionary ({node.value.id}[...]). "
                               "A bar has attributes: bar.open, bar.high, bar.low, bar.close, bar.volume, bar.ts.",
                               "In my Moonlight strategy, read bar fields as attributes, like bar.close, not "
                               "bar[\"close\"].", node.lineno)
                elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and \
                        isinstance(node.func.value, ast.Name) and node.func.value.id in ctx_names and \
                        node.func.attr == "can":
                    cap = _const(node.args[0]) if node.args else _MISSING
                    if isinstance(cap, str) and cap != "broker_brackets":
                        self.r.add("fields", f'Line {node.lineno} asks ctx.can("{cap}"). Contract v0.2 defines '
                                   'one capability, "broker_brackets"; any other answers False.',
                                   'In my Moonlight strategy, only ask ctx.can("broker_brackets").', node.lineno,
                                   warning=True)

    def _ctx_attr(self, node: ast.Attribute, a: str) -> None:
        line = node.lineno
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            if a == "state":
                self.r.add("state", f"Line {line} replaces ctx.state with a new object. Change its keys instead "
                           "(ctx.state[\"key\"] = value), so what was saved before a restart is kept.",
                           "In my Moonlight strategy, don't assign ctx.state = ...; set and read keys like "
                           "ctx.state[\"traded_today\"] instead.", line, warning=True)
            else:
                self.r.add("fields", f"Line {line} assigns ctx.{a}. ctx is filled in by Moonlight and is read-only; "
                           "only the contents of ctx.state are the strategy's to change.",
                           f"In my Moonlight strategy, don't assign ctx.{a}. Keep the strategy's own values in "
                           "ctx.state.", line)
            return
        if a in CTX_FIELDS or a.startswith("__"):
            return
        if a == "params":
            self.r.add("fields", f"Line {line} uses ctx.params. Moonlight has no ctx.params; settings are constants "
                       "written in the strategy file.",
                       "In my Moonlight strategy, replace ctx.params with constants at the top of the file.", line,
                       older=True)
        elif a in ("buy", "sell", "order", "place_order", "submit_order", "send_order", "flatten", "cancel",
                   "close_position", "exit"):
            self.r.add("fields", f"Line {line} calls ctx.{a}. A strategy doesn't place orders through ctx; on_bar "
                       "returns Order(...), Flatten(...) or Cancel(tag) and Moonlight acts on it.",
                       f"In my Moonlight strategy, replace ctx.{a}(...) with returning Order(...), Flatten(...) or "
                       "Cancel(tag) from on_bar.", line)
        else:
            self.r.add("fields", f"Line {line} uses ctx.{a}, which Moonlight doesn't provide. ctx has: "
                       f"{', '.join(CTX_FIELDS)}.",
                       f"In my Moonlight strategy, replace ctx.{a} with what Moonlight provides on ctx "
                       f"({', '.join(CTX_FIELDS)}), or keep the value in ctx.state.", line)

    # -- Order, Flatten, Cancel, returns ---------------------------------------------------
    def check_actions(self) -> None:
        for stmt in self.tree.body:
            names: list[tuple[str, int]] = []
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names = [(stmt.name, stmt.lineno)]
            elif isinstance(stmt, ast.Assign):
                names = [(t.id, stmt.lineno) for t in stmt.targets if isinstance(t, ast.Name)]
            for n, line in names:
                if n in ("Order", "Flatten", "Cancel"):
                    self.r.add("actions", f"Line {line} defines its own {n}. Moonlight provides Order, Flatten and "
                               "Cancel; a home-made one isn't understood.",
                               f"Remove the definition of {n} from my Moonlight strategy and use the {n} Moonlight "
                               "provides (no import needed).", line)
        sends_brackets, asks_brackets = False, False
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Call):
                fname = node.func.id if isinstance(node.func, ast.Name) else (
                    node.func.attr if isinstance(node.func, ast.Attribute) and
                    _root_name(node.func) in self.aliases and
                    self.aliases[_root_name(node.func)].startswith("moonlight_strategies") else None)
                if fname in self.interface_names and fname not in ("Bar", "Working", "Context"):
                    fname = self.aliases.get(fname, fname).split(".")[-1]
                if fname == "Order":
                    if self._check_order(node):
                        sends_brackets = True
                elif fname == "Flatten":
                    self._check_flatten(node)
                elif fname == "Cancel":
                    self._check_cancel(node)
                elif isinstance(node.func, ast.Attribute) and node.func.attr == "can":
                    if _const(node.args[0] if node.args else None) == "broker_brackets":
                        asks_brackets = True
            if isinstance(node, ast.Name) and node.id in OLDER_FORMAT_NAMES:
                self.r.add("version", f"Line {node.lineno} uses {node.id}, a name from an older Moonlight format. "
                           "Contract v0.2 uses Order(side, qty, type=...).",
                           f"Replace {node.id}(...) in my strategy with Order(...) from the current Moonlight "
                           "format.", node.lineno, older=True)
        if sends_brackets and not asks_brackets:
            self.r.add("actions", "The file sends broker brackets (stop_loss_ticks / take_profit_ticks) without "
                       "asking ctx.can(\"broker_brackets\"). On an account without broker brackets those orders "
                       "can't be placed as written.",
                       "In my Moonlight strategy, check ctx.can(\"broker_brackets\") before sending stop_loss_ticks "
                       "or take_profit_ticks, and manage the stop in the strategy when it returns False.",
                       warning=True)
        on_bar = self.top_funcs.get("on_bar")
        if on_bar is not None:
            for node in ast.walk(on_bar):
                if isinstance(node, ast.Return) and node.value is not None:
                    self._check_return(node)

    def _check_return(self, node: ast.Return) -> None:
        v, line = node.value, node.lineno
        kind = None
        if isinstance(v, ast.Constant) and v.value is not None:
            kind = type(v.value).__name__
        elif isinstance(v, (ast.Dict, ast.DictComp)):
            kind = "dict"
        elif isinstance(v, (ast.Set, ast.SetComp)):
            kind = "set"
        elif isinstance(v, ast.Tuple):
            kind = "tuple"
        if kind == "tuple":
            self.r.add("actions", f"Line {line} returns a tuple from on_bar. To send several actions, return a "
                       "list: [Order(...), Order(...)].",
                       "In my Moonlight strategy, make on_bar return a list (square brackets) when it sends "
                       "several actions.", line)
        elif kind:
            self.r.add("actions", f"Line {line} returns a {kind} from on_bar. on_bar returns None, one Order, "
                       "Flatten or Cancel, or a list of them.",
                       "In my Moonlight strategy, make on_bar return None, Order(...), Flatten(...), Cancel(tag), "
                       "or a list of these.", line)

    def _check_order(self, node: ast.Call) -> bool:
        """Check one Order(...) call. Returns True when it carries bracket ticks."""
        line = node.lineno
        if any(isinstance(a, ast.Starred) for a in node.args) or any(k.arg is None for k in node.keywords):
            return False
        args: dict[str, ast.AST] = {}
        if len(node.args) > len(ORDER_PARAMS):
            self.r.add("actions", f"Line {line} passes {len(node.args)} values to Order; it takes at most "
                       f"{len(ORDER_PARAMS)}: {', '.join(ORDER_PARAMS)}.",
                       "In my Moonlight strategy, write Order with keyword arguments, like "
                       "Order(\"BUY\", 1, type=\"limit\", price=..., reason=\"...\").", line)
            return False
        for p, a in zip(ORDER_PARAMS, node.args):
            args[p] = a
        brackets = False
        for k in node.keywords:
            if k.arg in ORDER_PARAMS:
                args[k.arg] = k.value
                continue
            self._unknown_order_kw(k.arg, line)
        if "side" not in args or "qty" not in args:
            self.r.add("actions", f"Line {line} creates an Order without a side and a qty. Order needs both, like "
                       "Order(\"BUY\", 1, reason=\"...\").",
                       "In my Moonlight strategy, give every Order a side (\"BUY\" or \"SELL\") and a qty (a whole "
                       "number of contracts).", line)
        side = _const(args.get("side"))
        if side is not _MISSING:
            if isinstance(side, str) and side.upper() in SIDES and side not in SIDES:
                self.r.add("actions", f'Line {line} uses side "{side}". Side is "BUY" or "SELL", in capitals.',
                           f'In my Moonlight strategy, write the side as "{side.upper()}".', line)
            elif side not in SIDES:
                self.r.add("actions", f"Line {line} uses side {side!r}. Side is \"BUY\" or \"SELL\".",
                           "In my Moonlight strategy, write every order side as \"BUY\" or \"SELL\".", line)
        qty = _const(args.get("qty"))
        if qty is not _MISSING and (isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0):
            self.r.add("actions", f"Line {line} asks for qty {qty!r}. qty is a whole positive number of contracts, "
                       "like 1.",
                       "In my Moonlight strategy, make every order's qty a whole positive number of contracts "
                       "(an int like 1, not 1.5, 0 or True).", line)
        otype = _const(args.get("type"))
        if otype is not _MISSING and otype not in ORDER_TYPES:
            hint = f' Write "{otype.lower()}".' if isinstance(otype, str) and otype.lower() in ORDER_TYPES else ""
            self.r.add("actions", f"Line {line} uses order type {otype!r}. Contract v0.2 has \"market\", \"limit\" "
                       f"and \"stop\".{hint}",
                       "In my Moonlight strategy, use only type=\"market\", \"limit\" or \"stop\" (lower case). "
                       "Trailing stops are not in contract v0.2; move the stop yourself on each bar.", line)
        if otype in ("limit", "stop"):
            price = args.get("price")
            if price is None or _const(price) is None:
                self.r.add("actions", f"Line {line} creates a {otype} order without a price. Limit and stop orders "
                           "need price=...",
                           f"In my Moonlight strategy, give the {otype} order on line {line} a price=.", line)
        for tk in ("stop_loss_ticks", "take_profit_ticks"):
            if tk in args:
                if _const(args[tk]) is not None:
                    brackets = True
                self._check_ticks(tk, args[tk], line)
        reason = args.get("reason")
        if reason is None:
            self.r.add("reasons", f"Line {line} creates an Order without a reason.",
                       "In my Moonlight strategy, give every Order a short plain-language reason=\"...\" that says "
                       "why it trades, for example reason=\"Close broke above the 20-bar high\".", line)
        else:
            self._check_reason_literal(reason, line, "Order")
        tag = _const(args.get("tag"))
        if tag is not _MISSING and not isinstance(tag, str):
            self.r.add("actions", f"Line {line} uses tag {tag!r}. A tag is text, like tag=\"entry\".",
                       "In my Moonlight strategy, make every order tag a short text label.", line)
        return brackets

    def _unknown_order_kw(self, kw: str, line: int) -> None:
        if kw in ("stop_loss", "take_profit"):
            self.r.add("version", f"Line {line} uses {kw}=, from an older Moonlight format. Contract v0.2 uses "
                       f"{kw}_ticks= and the value is in ticks, not points.",
                       f"In my Moonlight strategy, replace {kw}= with {kw}_ticks= and give the value as a whole "
                       "number of ticks (on MNQ, 20 points is 80 ticks).", line, older=True)
            return
        hints = {
            "quantity": "use qty", "size": "use qty", "contracts": "use qty", "order_type": "use type",
            "limit_price": "use price", "stop_price": "use price", "symbol": "an order is always for SYMBOL",
            "stop": "use stop_loss_ticks (in ticks)", "target": "use take_profit_ticks (in ticks)",
            "sl": "use stop_loss_ticks (in ticks)", "tp": "use take_profit_ticks (in ticks)",
            "trail_ticks": "trailing stops are not in contract v0.2", "account": "a strategy never names an account",
        }
        hint = hints.get(kw, f"Order takes {', '.join(ORDER_PARAMS)}")
        self.r.add("actions", f"Line {line} passes {kw}= to Order, which has no such parameter ({hint}).",
                   f"In my Moonlight strategy, remove {kw}= from Order; Order takes only {', '.join(ORDER_PARAMS)}.",
                   line)

    def _check_ticks(self, name: str, node: ast.AST, line: int) -> None:
        v = _const(node)
        if v is None:
            return
        if v is not _MISSING:
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                self.r.add("ticks", f"Line {line} sets {name} to {v!r}. It must be a whole number of ticks.",
                           f"In my Moonlight strategy, set {name} to a whole number of ticks, like 40.", line)
            elif isinstance(v, float) and not v.is_integer():
                self.r.add("ticks", f"Line {line} sets {name}={v}, which is not a whole number of ticks. It looks "
                           "like points.",
                           f"In my Moonlight strategy, give {name} in whole ticks, not points (on MNQ one point is "
                           f"4 ticks, so {v} points would be {name}={round(v * 4)}). Check the tick size of SYMBOL.",
                           line)
            elif v <= 0:
                self.r.add("ticks", f"Line {line} sets {name}={v}. It must be a positive whole number of ticks.",
                           f"In my Moonlight strategy, set {name} to a positive whole number of ticks.", line)
            elif isinstance(v, float):
                self.r.add("ticks", f"Line {line} sets {name}={v}, a decimal. Ticks are whole numbers; write "
                           f"{int(v)}. If this was meant as points, convert it to ticks.",
                           f"In my Moonlight strategy, write {name} as a whole number of ticks ({int(v)}), and "
                           "check it is ticks, not points.", line, warning=True)
            return
        names = {n.id.lower() for n in ast.walk(node) if isinstance(n, ast.Name)} | \
                {n.attr.lower() for n in ast.walk(node) if isinstance(n, ast.Attribute)}
        if any("point" in n or n.endswith("pts") or n == "pts" for n in names):
            self.r.add("ticks", f"Line {line} sets {name} from a value named in points. {name} is in ticks.",
                       f"In my Moonlight strategy, convert points to ticks before passing {name} (on MNQ one point "
                       "is 4 ticks), and name the value in ticks.", line, warning=True)
        has_div = any(isinstance(n, ast.BinOp) and isinstance(n.op, ast.Div) for n in ast.walk(node))
        rounded = isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("int", "round")
        if has_div and not rounded:
            self.r.add("ticks", f"Line {line} computes {name} with a division, which can give a fraction of a "
                       "tick.", f"In my Moonlight strategy, wrap the {name} calculation in int(round(...)) so it "
                       "is a whole number of ticks.", line, warning=True)

    def _check_reason_literal(self, node: ast.AST, line: int, what: str) -> None:
        v = _const(node)
        if v is _MISSING:
            return
        text = v.strip() if isinstance(v, str) else ""
        if not text or text.strip(".…?! ").lower() in ("", "reason", "todo", "tbd", "none", "n/a", "x"):
            self.r.add("reasons", f"Line {line} gives this {what} an empty or placeholder reason ({v!r}).",
                       f"In my Moonlight strategy, give the {what} on line {line} a short plain-language reason "
                       "that says why it trades.", line)
        elif len(text.split()) < 2:
            self.r.add("reasons", f"Line {line} gives this {what} a one-word reason ({v!r}). The trader reads "
                       "it in the log to know why the strategy acted.",
                       f"In my Moonlight strategy, make the reason on line {line} a short sentence that says why.",
                       line, warning=True)

    def _check_flatten(self, node: ast.Call) -> None:
        reason = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == "reason"), None)
        for k in node.keywords:
            if k.arg not in ("reason", None):
                self.r.add("actions", f"Line {node.lineno} passes {k.arg}= to Flatten, which takes only reason=.",
                           "In my Moonlight strategy, call Flatten(reason=\"...\") only.", node.lineno)
        if reason is None:
            self.r.add("reasons", f"Line {node.lineno} flattens without a reason. The trader sees the reason in "
                       "the log.", "In my Moonlight strategy, give every Flatten a plain-language reason=\"...\".",
                       node.lineno, warning=True)
        else:
            self._check_reason_literal(reason, node.lineno, "Flatten")

    def _check_cancel(self, node: ast.Call) -> None:
        tag = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == "tag"), None)
        bad_kw = [k.arg for k in node.keywords if k.arg not in ("tag", None)]
        v = _const(tag) if tag is not None else _MISSING
        if tag is None or (v is not _MISSING and (not isinstance(v, str) or not v.strip())) or bad_kw:
            self.r.add("cancels", f"Line {node.lineno} cancels without a tag. Cancel(tag) pulls the working "
                       "orders that carry that tag.",
                       "In my Moonlight strategy, give each order a tag=\"...\" when you send it, and cancel it with "
                       "Cancel(\"that tag\").", node.lineno)

    # -- module-level state -------------------------------------------------------------
    def check_state(self) -> None:
        mutable: dict[str, int] = {}
        for name, stmt in self.module_vars.items():
            value = stmt.value if isinstance(stmt, (ast.Assign, ast.AnnAssign)) else None
            if value is None or name in ("NAME", "SYMBOL", "TIMEFRAME"):
                continue
            if isinstance(value, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)):
                mutable[name] = stmt.lineno
            elif isinstance(value, ast.Call):
                fn = (self.resolve(value.func) or "").split(".")[-1]
                if fn == "deque" and any(k.arg == "maxlen" for k in value.keywords) or (
                        fn == "deque" and len(value.args) >= 2):
                    continue  # a bounded rolling window: warm-up bars rebuild it
                if fn in MUTABLE_FACTORIES or (fn[:1].isupper() and fn not in ("Order", "Flatten", "Cancel")):
                    mutable[name] = stmt.lineno
        reported: set[str] = set()
        for fn in ast.walk(self.tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            local = set(_params(fn))
            for node in ast.walk(fn):
                if isinstance(node, ast.Global):
                    for n in node.names:
                        if n not in reported:
                            reported.add(n)
                            self._state_warning(n, node.lineno, "changes the module variable {n} with \"global\"")
                elif isinstance(node, ast.Assign) or isinstance(node, ast.AugAssign) or isinstance(node, ast.Delete):
                    targets = node.targets if isinstance(node, (ast.Assign, ast.Delete)) else [node.target]
                    for t in targets:
                        if isinstance(t, ast.Name):
                            local.add(t.id)
                        elif isinstance(t, (ast.Subscript, ast.Attribute)):
                            root = _root_name(t)
                            if root in mutable and root not in local and root not in reported:
                                reported.add(root)
                                self._state_warning(root, node.lineno, "changes the module variable {n}")
                elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and \
                        node.func.attr in MUTATING_METHODS:
                    root = _root_name(node.func.value)
                    if root in mutable and root not in local and root not in reported:
                        reported.add(root)
                        self._state_warning(root, node.lineno, "changes the module variable {n}")

    def _state_warning(self, n: str, line: int, what: str) -> None:
        self.r.add("state", f"Line {line} {what.format(n=n)}. Module variables reset when Moonlight restarts the "
                   f"strategy; warm-up bars rebuild price history, but not facts like \"already traded today\".",
                   f"In my Moonlight strategy, if {n} holds anything that must survive a restart (already traded "
                   f"today, which leg of a scale-in), keep it in ctx.state instead, for example ctx.state[\"{n}\"]. "
                   "Price history that warm-up bars rebuild can stay where it is.", line, warning=True)

    # -- older formats -------------------------------------------------------------------
    def check_older_format(self) -> None:
        for node in ast.walk(self.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in OLDER_FORMAT_FUNCS:
                self.r.add("version", f"Line {node.lineno} defines {node.name}, from an older Moonlight format. "
                           "Contract v0.2 calls on_bar(bar, ctx).",
                           f"Replace {node.name} in my strategy with a module-level def on_bar(bar, ctx): from the "
                           "current Moonlight format.", node.lineno, older=True)
            elif isinstance(node, ast.ClassDef):
                bases = {(_dotted(b) or "").split(".")[-1] for b in node.bases}
                if node.name == "Strategy" or bases & {"Strategy", "MoonlightStrategy", "BaseStrategy"}:
                    self.r.add("version", f"Line {node.lineno} defines a Strategy class, from an older Moonlight "
                               "format. Contract v0.2 is a plain file with NAME, SYMBOL, TIMEFRAME and on_bar(bar, "
                               "ctx).", "Rewrite my strategy without a Strategy class, in the current Moonlight "
                               "format.", node.lineno, older=True)
