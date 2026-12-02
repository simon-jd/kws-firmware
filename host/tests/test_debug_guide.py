"""docs/review/debug-episode-guide.md names firmware symbols, struct fields, shell commands, console fields, Kconfig
options, build targets, scripts, host commands and board tests. These checks fail when a name the guide uses no
longer exists, so a rename in the code fails here instead of leaving the guide wrong:

- the symbol and function tables of section 4.5: each name is defined in the file its row gives;
- gdb commands: functions in break/tbreak/dprintf, 'file.c'::statics, struct fields after `kws_ring.`, `r->`,
  `s->`, `sched.`, `wire.` and slot indexing, and every variable in a break condition, dprintf argument, watch or
  print (at a function breakpoint, parameters and file-scope names visible from its source file);
- section 1: the functions in the diagram and in the Code column of its table;
- every name in backticks that has an underscore occurs in the sources, Kconfig fragments, scripts, host tools or
  board tests;
- `kws <sub>` shell commands, the S and R field tables and the V fields, `CONFIG_KWS_*` options, build targets,
  repository paths, `kwshost` subcommands and options and its CHECK INCOMPLETE exit code, options passed to
  scripts/flash.sh and scripts/board-test.sh, shell functions used after sourcing a script, board test names;
- board-only commands sit under a "(board)" mark; each separate debug server is followed by a GDB
  client for the same image and port. Connections to flashed images preserve their ELF, and the
  manual VCOM capture and sender use the same port and the board's baud rate.

Not checked: what the prose says a name means, names written without backticks and without an underscore in running
text, and fields of Zephyr's own structs (`report_q.used_msgs` is struct k_msgq's), which are not in this repository.

The checks are functions of (guide text, repository texts), so the negative tests at the end can feed them mutated
copies and show that each check catches what it is for.
"""

import os
import re
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from kwshost import cli

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / "docs" / "review" / "debug-episode-guide.md"
SOURCE_DIRS = ("app/src", "lib/kwscore")
SOURCE_SUFFIXES = {".c", ".cpp", ".h"}


def _repo_texts() -> dict:
    """Relative path -> text for the C/C++ sources and the other files the checks read."""
    texts = {}
    for d in SOURCE_DIRS:
        for p in sorted((ROOT / d).rglob("*")):
            if p.suffix in SOURCE_SUFFIXES and p.is_file():
                texts[p.relative_to(ROOT).as_posix()] = p.read_text()
    for rel in ("app/Kconfig", "host/kwshost/cli.py"):
        texts[rel] = (ROOT / rel).read_text()
    for pattern in ("scripts/*.sh", "scripts/lib/*.sh", "host/kwshost/*.py", "app/*.conf", "app/boards/*.conf"):
        for p in sorted(ROOT.glob(pattern)):
            texts[p.relative_to(ROOT).as_posix()] = p.read_text()
    for p in sorted((ROOT / "tests" / "board").glob("*.py")):
        texts[p.relative_to(ROOT).as_posix()] = p.read_text()
    return texts


@pytest.fixture(scope="module")
def guide() -> str:
    assert GUIDE.is_file(), f"{GUIDE.relative_to(ROOT)} is missing"
    return GUIDE.read_text()


@pytest.fixture(scope="module")
def repo() -> dict:
    return _repo_texts()


# --- parsing helpers -------------------------------------------------------------------------------------------


def _strip_c_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    return re.sub(r"//[^\n]*", " ", text)


def _defines(text: str, name: str, extern_only: bool = False) -> bool:
    """`name` is defined at file scope in this C/C++ text: a function body, a variable, or a Zephyr DEFINE macro.
    With `extern_only`, a `static` definition does not count (it is not visible from other files)."""
    text = _strip_c_comments(text)
    n = re.escape(name)
    if extern_only:
        # File-local definitions in these sources put the storage class on the declaration line.
        text = re.sub(r"^.*\bstatic\b.*$", "", text, flags=re.M)
    # Function definition: a line starting at column 0 with `name(`, whose statement opens a body before any `;`.
    for m in re.finditer(rf"^[A-Za-z_][^\n;{{}}]*?\b{n}\s*\(", text, re.M):
        rest = text[m.end():]
        brace, semi = rest.find("{"), rest.find(";")
        if brace != -1 and (semi == -1 or brace < semi):
            return True
    # Variable at file scope: `<type> name;`, `<type> name[...];`, `<type> name = ...`.
    if re.search(rf"^[A-Za-z_][^\n;(){{}}]*\b{n}\s*(\[[^\]\n]*\])?\s*(=|;)", text, re.M):
        return True
    return re.search(rf"\b[A-Z_]+(?:DEFINE|DECLARE)\(\s*{n}\b", text) is not None


def _struct_fields(repo: dict, struct: str) -> set:
    for rel, text in repo.items():
        if not rel.endswith(".h"):
            continue
        m = re.search(rf"\bstruct {struct} \{{(.*?)\n\}};", _strip_c_comments(text), re.S)
        if m:
            fields = set()
            for decl in m.group(1).split(";"):
                parts = [x.strip() for x in decl.split(",")]
                # `uint32_t ok, crc, proto;`: the first part ends with a name, the others are names.
                first = re.search(r"(\w+)\s*(?:\[[^\]]*\])?$", parts[0])
                if first and len(parts[0].split()) >= 2:
                    fields.add(first.group(1))
                    fields.update(re.match(r"\w+", x).group(0) for x in parts[1:] if re.match(r"\w+", x))
            return fields
    raise AssertionError(f"struct {struct} not found in the headers")


def _section(guide: str, title: str) -> str:
    # Ends at the next ## or ### heading; a `# (board)` comment inside a code block is not one.
    m = re.search(rf"^##+ {re.escape(title)}\n(.*?)(?=^##+ |\Z)", guide, re.M | re.S)
    assert m, f"guide has no section {title!r}"
    return m.group(1)


def _tables(text: str) -> list:
    """(header cells, body rows) of every Markdown table in `text`."""
    sep = re.compile(r"^\|[-|\s]+\|$")
    cells = lambda line: [c.strip() for c in line.strip().strip("|").split("|")]
    tables, lines, i = [], text.splitlines(), 0
    while i < len(lines):
        if lines[i].startswith("|") and i + 1 < len(lines) and sep.match(lines[i + 1]):
            header, rows, i = cells(lines[i]), [], i + 2
            while i < len(lines) and lines[i].startswith("|"):
                rows.append(cells(lines[i]))
                i += 1
            tables.append((header, rows))
        else:
            i += 1
    return tables


def _table_rows(text: str) -> list:
    return [row for _header, rows in _tables(text) for row in rows]


def _units(guide: str) -> list:
    """Paragraphs, list items and table rows of the guide, each joined into one string."""
    units, cur = [], []
    for line in guide.splitlines():
        if not line.strip() or re.match(r"(- |\| |\d+\. |#)", line):
            if cur:
                units.append(" ".join(cur))
            cur = [line] if line.strip() else []
        else:
            cur.append(line.strip())
    if cur:
        units.append(" ".join(cur))
    return units


def _ticked(cell: str) -> list:
    return re.findall(r"`([^`]+)`", cell)


def _code_blocks(guide: str) -> list:
    return re.findall(r"^```[a-z]*\n(.*?)^```", guide, re.M | re.S)


def _console_format(text: str, kind: str) -> set:
    """Field names of one `KWS <kind>` printk format: `name=` keys in its string literals."""
    m = re.search(rf'printk\("KWS {kind} (.*?)\\n"\s*,', text, re.S)
    assert m, f"no KWS {kind} printk"
    literal = "".join(re.findall(r'"([^"]*)"', '"' + m.group(1) + '"'))
    return set(re.findall(r"(\w+)=", literal))


# --- the checks ------------------------------------------------------------------------------------------------


def symbol_problems(guide: str, repo: dict) -> list:
    """Each symbol and function in the tables of section 4.5 is defined in the file its row names."""
    probs = []
    for row in _table_rows(_section(guide, "4.5 Symbols")):
        names = [t for t in _ticked(row[0]) if re.fullmatch(r"\w+", t)]
        files = [t for t in _ticked(" ".join(row[1:3])) if re.fullmatch(r"[\w/]+\.(c|cpp|h)", t)]
        assert names and len(files) == 1, f"symbol row without a name or one file: {row}"
        rel = files[0]
        if rel not in repo:
            probs.append(f"{rel}: no such source file (row {row[0]})")
            continue
        probs += [f"{name}: not defined in {rel}" for name in names if not _defines(repo[rel], name)]
    return probs


def qualified_problems(guide: str, repo: dict) -> list:
    """gdb's 'file.c'::name: the name is defined in that file under app/src."""
    probs = []
    for fname, name in sorted(set(re.findall(r"'(\w+\.c)'::(\w+)", guide))):
        rel = f"app/src/{fname}"
        if rel not in repo:
            probs.append(f"'{fname}'::{name}: no {rel}")
        elif not _defines(repo[rel], name):
            probs.append(f"'{fname}'::{name}: {name} not defined in {rel}")
    return probs


def gdb_function_problems(guide: str, repo: dict) -> list:
    """Every function named in a break, tbreak or dprintf command is defined in the sources."""
    probs = []
    # gdb commands are written in backticks or on their own line in a code block, never in running text.
    names = set(re.findall(r"(?:^|`)(?:break|tbreak|dprintf) (\w+)", guide, re.M))
    sources = [t for rel, t in repo.items() if Path(rel).suffix in SOURCE_SUFFIXES]
    for name in sorted(names):
        if not any(_defines(t, name) for t in sources):
            probs.append(f"break/dprintf {name}: no such function")
    return probs


# Variable or pointer prefixes in the guide's gdb expressions and the struct each one has.
# The lookbehind keeps file names such as lib/kwscore/src/sched.c out.
FIELD_OWNERS = (
    (r"(?<![\w/])kws_ring\.(\w+)", "kws_ring"),
    (r"(?<![\w/])r->(\w+)", "kws_ring"),
    (r"(?<![\w/])slots\[[^\]]*\]\.(\w+)", "kws_frame"),
    (r"(?<![\w/])sched\.st\.(\w+)", "kws_stats"),
    (r"(?<![\w/])sched\.(?!st\.)(\w+)", "kws_sched"),
    (r"(?<![\w/])s->(\w+)", "kws_sched"),
    (r"(?<![\w/])wire\.(\w+)", "kws_wire_rx"),
)


def field_problems(guide: str, repo: dict) -> list:
    """Struct fields in gdb expressions and in the field column of the symbol table exist in their structs."""
    probs = []
    used = {}
    for pattern, struct in FIELD_OWNERS:
        for f in re.findall(pattern, guide):
            used.setdefault(struct, set()).add(f)
    owners = {"kws_ring": "kws_ring", "sched": "kws_sched", "wire": "kws_wire_rx"}
    for row in _table_rows(_section(guide, "4.5 Symbols")):
        names = _ticked(row[0])
        if len(names) == 1 and names[0] in owners and len(row) >= 4:
            for t in _ticked(row[3]):
                if t.startswith("st.") and re.fullmatch(r"st\.\w+", t):
                    used.setdefault("kws_stats", set()).add(t[3:])
                elif re.fullmatch(r"\w+", t):
                    used.setdefault(owners[names[0]], set()).add(t)
    for struct, fields in sorted(used.items()):
        have = _struct_fields(repo, struct)
        probs += [f"struct {struct} has no field {f}" for f in sorted(fields - have)]
    return probs


def shell_problems(guide: str, repo: dict) -> list:
    """Every `kws <sub>` the guide types is registered in app/src/shell_cmds.c."""
    registered = set(re.findall(r"SHELL_CMD_ARG\(\s*(\w+)\s*,", repo["app/src/shell_cmds.c"]))
    used = set(re.findall(r"\bkws (\w+)", guide))
    return [f"kws {c}: not a registered shell command" for c in sorted(used - registered)]


def _v_fields_used(guide: str) -> set:
    """`name=` in backticks, in a paragraph, list item or table row that speaks of the V line."""
    used = set()
    for unit in _units(guide):
        if "V line" in unit:
            used.update(re.findall(r"`(\w+)=`", unit))
    return used


def console_field_problems(guide: str, repo: dict) -> list:
    """The fields in the "S field" and "R field" tables of section 4.1 are printed by app/src/report.c; the V fields
    the guide names (`git=` and the like) are printed by app/src/version.c."""
    probs = []
    tables = {h[0]: rows for h, rows in _tables(_section(guide, "4.1 Console lines"))}
    for kind in ("S", "R"):
        assert f"{kind} field" in tables, f"section 4.1 has no '{kind} field' table"
        have = _console_format(repo["app/src/report.c"], kind)
        for row in tables[f"{kind} field"]:
            names = [t for t in _ticked(row[0]) if re.fullmatch(r"\w+", t)]
            assert names, f"{kind} field row without a field: {row}"
            probs += [f"{kind} field {n}: not printed by report.c" for n in names if n not in have]
    v_have = _console_format(repo["app/src/version.c"], "V")
    for name in sorted(_v_fields_used(guide)):
        if name not in v_have:
            probs.append(f"V field {name}=: not printed by version.c")
    return probs


def kconfig_problems(guide: str, repo: dict) -> list:
    have = set(re.findall(r"^config (KWS_\w+)", repo["app/Kconfig"], re.M))
    used = set(re.findall(r"\bCONFIG_(KWS_\w+)", guide))
    return [f"CONFIG_{k}: not in app/Kconfig" for k in sorted(used - have)]


def build_target_problems(guide: str, repo: dict) -> list:
    labels = set()
    for m in re.finditer(r"^\s*([\w|-]+)\)", repo["scripts/build.sh"], re.M):
        labels.update(m.group(1).split("|"))
    used = set(re.findall(r"scripts/build\.sh ([\w-]+)", guide))
    for row in _table_rows(_section(guide, "2. Images, console and the clip")):
        if row and row[0].startswith("`"):
            used.update(t for t in _ticked(row[0]) if re.fullmatch(r"[\w-]+", t))
    return [f"build target {t}: not in scripts/build.sh" for t in sorted(used - labels)]


# A path followed by a placeholder or a glob (docs/results/m2/<stamp>-<test>.log) is not checked.
PATH_RE = re.compile(r"(?<![\w./-])(?:\.\./)?((?:app|lib|host|scripts|tests|docs)/[\w./-]++)(?![<*])")


def path_problems(guide: str, root: Path = ROOT) -> list:
    """Repository paths in the guide exist (paths with placeholders or globs are skipped)."""
    probs = []
    for raw in sorted(set(PATH_RE.findall(guide))):
        p = raw.rstrip(".,;:")
        if not (root / p).exists():
            probs.append(f"{p}: no such path")
    return probs


def host_command_problems(guide: str, repo: dict) -> list:
    """`kwshost <cmd>` subcommands and their `--options` exist in host/kwshost/cli.py; the exit code the guide gives
    for CHECK INCOMPLETE is the one cli.py returns."""
    text = repo["host/kwshost/cli.py"]
    subs = set(re.findall(r'add_parser\("([\w-]+)"\)', text))
    opts = set(re.findall(r'"(--[\w-]+)"', text))
    probs = []
    for line in guide.replace("\\\n", " ").splitlines():  # a shell line continued with a backslash is one line
        for m in re.finditer(r"\bkwshost ([\w-]+)", line):
            if m.group(1) not in subs:
                probs.append(f"kwshost {m.group(1)}: no such subcommand")
        if "kwshost " in line:
            # Options written as text in a table or list cell are kept; only real-looking flags are checked.
            probs += [f"{o}: not a kwshost option" for o in re.findall(r"(?<![\w-])(--[a-z][\w-]*)", line)
                      if o not in opts]
    rc = re.search(r"\bCHECK_INCOMPLETE_RC = (\d+)", text)
    if not rc or f"{rc.group(1)} `CHECK INCOMPLETE`" not in guide:
        probs.append(f"guide does not give CHECK INCOMPLETE as exit {rc.group(1) if rc else '?'}")
    return probs


def board_test_problems(guide: str, repo: dict) -> list:
    """Board-test names (test_...) in the guide are test functions in tests/board."""
    defined = set()
    for rel, text in repo.items():
        if rel.startswith("tests/board/"):
            defined.update(re.findall(r"^def (test_\w+)\(", text, re.M))
    used = set(re.findall(r"\b(test_[a-z0-9_]+)\b(?!\.py)", guide))
    return [f"{t}: no such board test" for t in sorted(used - defined)]


C_WORDS = {"sizeof", "if", "struct", "unsigned", "int"}


def _function_scope(repo: dict, fn: str) -> tuple:
    """(file, parameter names) of the definition of function `fn` in the C/C++ sources (no names if it takes none)."""
    for rel, text in repo.items():
        if Path(rel).suffix not in SOURCE_SUFFIXES:
            continue
        m = re.search(rf"^[A-Za-z_][^\n;{{}}]*?\b{re.escape(fn)}\s*\(([^)]*)\)\s*\{{", _strip_c_comments(text), re.M)
        if m:
            names = set()
            for decl in m.group(1).split(","):
                n = re.search(r"(\w+)\s*(?:\[[^\]]*\])?\s*$", decl.strip())
                if n and n.group(1) != "void":
                    names.add(n.group(1))
            return rel, names
    raise AssertionError(f"no definition of {fn}")


def _free_names(expr: str) -> set:
    """Identifiers in a gdb expression that name a variable: not a field (after `.` or `->`), not a file-qualified
    static ('file.c'::name, checked by qualified_problems), not a placeholder (<n>), not a string or a number."""
    expr = re.sub(r'"[^"]*"', " ", expr)
    expr = re.sub(r"'[\w.]+'::\w+(?:\.\w+)*", " ", expr)
    expr = re.sub(r"<[^>]*>", " ", expr)
    return {m.group(1) for m in re.finditer(r"(?<![\w.>])(?<!->)([A-Za-z_]\w*)", expr)} - C_WORDS


def _is_global(repo: dict, name: str, from_file: str | None = None) -> bool:
    return any(_defines(t, name, extern_only=from_file is not None and rel != from_file)
               for rel, t in repo.items() if Path(rel).suffix in SOURCE_SUFFIXES)


def _gdb_commands(guide: str) -> list:
    """(context function or None, command) for every gdb command the guide gives: the command column of the
    section 4.6 table (a break row's "Then look at" prints run in that function's frame), the inline `print`
    commands in that column, break/tbreak/dprintf commands in backticks in the running text, and the lines of the
    code blocks that start with a gdb command."""
    cmds = []
    for row in _table_rows(_section(guide, "4.6 Debugger")):
        own = [c for c in _ticked(row[0]) if re.match(r"(break|tbreak|watch|dprintf) ", c)]
        fns = [re.match(r"(?:break|tbreak|dprintf) (\w+)", c).group(1) for c in own
               if re.match(r"(?:break|tbreak|dprintf) \w+", c)]
        ctx = fns[0] if len(fns) == 1 else None
        cmds += [(ctx if not c.startswith("watch ") else None, c) for c in own]
        cmds += [(ctx, c) for c in _ticked(row[2]) if c.startswith("print ")]
    for block in _code_blocks(guide):
        for line in block.splitlines():
            line = line.strip()
            if re.match(r"(print|watch|break|tbreak|dprintf) ", line):
                cmds.append((None, line))
    prose = re.sub(r"^```[a-z]*\n.*?^```", "", guide, flags=re.M | re.S)
    for unit in _units(prose):
        if not unit.startswith("|"):
            cmds += [(None, c) for c in _ticked(unit) if re.match(r"(?:break|tbreak|dprintf) \w+", c)]
    return cmds


def gdb_expression_problems(guide: str, repo: dict) -> list:
    """Every variable in a gdb condition, dprintf argument, watch or print names something gdb can see there.
    At a breakpoint on a function (its condition, its dprintf arguments, and the prints run in its frame): a
    parameter of that function, a variable at file scope in that function's own file, or a non-static variable at
    file scope in any file. Elsewhere: a variable at file scope in any file (gdb finds a static by name too)."""
    probs = []
    for ctx, cmd in _gdb_commands(guide):
        m = re.match(r"(?:break|tbreak) (\w+)(?: if (.*))?$", cmd)
        d = re.match(r"dprintf (\w+),(.*)$", cmd)
        if m:
            fn, expr = m.group(1), m.group(2) or ""
        elif d:
            fn, expr = d.group(1), d.group(2)
        else:
            fn, expr = ctx, re.sub(r"^(print|watch) ", "", cmd)
        names = _free_names(expr)
        if not names:
            continue
        rel, params = _function_scope(repo, fn) if fn and _is_global(repo, fn) else (None, set())
        for name in sorted(names - params):
            if not _is_global(repo, name, from_file=rel):
                probs.append(f"`{cmd}`: {name} is out of scope" + (f" in {fn}" if fn else ""))
    return probs


def pipeline_problems(guide: str, repo: dict) -> list:
    """The functions in the section 1 diagram (`name()`) and the Code column of its table are defined in the sources,
    in the file the row names when it names one."""
    probs = []
    sec = _section(guide, "1. Where a frame can go missing")
    for block in _code_blocks(sec):
        for name in sorted(set(re.findall(r"\b(\w+)\(\)", block))):
            if not _is_global(repo, name):
                probs.append(f"diagram: {name}() is not defined in the sources")
    for header, rows in _tables(sec):
        if "Code" not in header:
            continue
        col = header.index("Code")
        for row in rows:
            ticks = _ticked(row[col])
            files = [x for x in ticks if re.fullmatch(r"[\w/]+\.(c|cpp|h)", x)]
            for name in (x for x in ticks if re.fullmatch(r"\w+", x)):
                if files and files[0] in repo:
                    if not _defines(repo[files[0]], name):
                        probs.append(f"section 1: {name} is not defined in {files[0]}")
                elif files:
                    probs.append(f"section 1: no file {files[0]}")
                elif not _is_global(repo, name):
                    probs.append(f"section 1: {name} is not defined in the sources")
    return probs


# Names of Zephyr's own (struct k_msgq's field), which the repository does not spell out.
ZEPHYR_NAMES = {"used_msgs"}


def mention_problems(guide: str, repo: dict) -> list:
    """Every name in backticks that has an underscore (`rx_ovr`, `check_accounting`, `kws_vcom_port`,
    `KWS_FRAME_F_STREAM`) occurs as a word in the sources, Kconfig fragments, scripts, host package or board
    tests."""
    corpus = "\n".join(repo.values())
    words = set(re.findall(r"\w+", corpus))
    used = {t for t in re.findall(r"`([A-Za-z_]\w*)`", guide) if "_" in t.strip("_")}
    return [f"`{t}`: not in the sources, scripts, host tools or board tests"
            for t in sorted(used - words - ZEPHYR_NAMES)]


def script_option_problems(guide: str, repo: dict) -> list:
    """A function called after sourcing a script (`. scripts/lib/vcom.sh && kws_vcom_port`) is defined in it; options
    passed to scripts/flash.sh are cases in its argument loop; long options passed to scripts/board-test.sh (it hands
    them to pytest) are added in tests/board/conftest.py."""
    flash = set(re.findall(r"^\s*(-[\w-]+)\)", repo["scripts/flash.sh"], re.M))
    probs = []
    for script, fn in sorted(set(re.findall(r"\. (scripts/[\w/]+\.sh) && (\w+)", guide))):
        if script not in repo or not re.search(rf"^{fn}\(\)", repo[script], re.M):
            probs.append(f"{fn}: not a function in {script}")
    board = set(re.findall(r'addoption\("(--[\w-]+)"', repo["tests/board/conftest.py"]))
    for line in guide.replace("\\\n", " ").splitlines():
        if "flash.sh" in line:
            probs += [f"flash.sh {o}: not an option of scripts/flash.sh"
                      for o in re.findall(r"(?<![\w-])(--?[a-z][\w-]*)", line) if o not in flash]
        if "board-test.sh" in line:
            probs += [f"board-test.sh {o}: not an option in tests/board/conftest.py"
                      for o in re.findall(r"(?<![\w-])(--[a-z][\w-]*)", line) if o not in board]
    return probs


BOARD_ONLY = (
    r"\bwest (?:attach|debug|debugserver|flash)\b",
    r"scripts/flash\.sh",
    r"board-test\.sh m\d",
    r"\bkws_vcom_port\b",
    r"^screen ",
    r"kws-firmware_stream",
)


def mark_problems(guide: str) -> list:
    """In code blocks, a board-only command sits under a `# (board)` comment, never under `# (QEMU)`."""
    probs = []
    for block in _code_blocks(guide):
        mark = None
        for line in block.splitlines():
            m = re.match(r"#\s*\((board|QEMU)\)", line)
            if m:
                mark = m.group(1)
                continue
            if any(re.search(p, line) for p in BOARD_ONLY) and mark != "board":
                probs.append(f"board-only command not under (board): {line.strip()}")
    return probs


# --- the guide as it is ----------------------------------------------------------------------------------------


def test_guide_symbols_are_defined_where_it_says(guide, repo):
    assert not symbol_problems(guide, repo), symbol_problems(guide, repo)


def test_guide_file_qualified_statics_exist(guide, repo):
    assert re.search(r"'consumer\.c'::sched", guide), "the guide's gdb steps use 'consumer.c'::sched"
    assert not qualified_problems(guide, repo), qualified_problems(guide, repo)


def test_guide_breakpoint_functions_exist(guide, repo):
    assert not gdb_function_problems(guide, repo), gdb_function_problems(guide, repo)


def test_guide_struct_fields_exist(guide, repo):
    assert not field_problems(guide, repo), field_problems(guide, repo)


def test_guide_shell_commands_are_registered(guide, repo):
    assert {"stats", "reset", "inject"} <= set(re.findall(r"\bkws (\w+)", guide))
    assert not shell_problems(guide, repo), shell_problems(guide, repo)


def test_guide_console_fields_are_printed(guide, repo):
    assert {"git", "slots", "clip", "clk"} <= _v_fields_used(guide)
    assert not console_field_problems(guide, repo), console_field_problems(guide, repo)


def test_guide_kconfig_options_exist(guide, repo):
    assert not kconfig_problems(guide, repo), kconfig_problems(guide, repo)


def test_guide_build_targets_exist(guide, repo):
    assert not build_target_problems(guide, repo), build_target_problems(guide, repo)


@pytest.mark.parametrize("image", ["qemu-m33", "qemu-m33-stream", "frdm", "frdm-stream", "frdm-stream-vcom"])
def test_guide_pairs_debug_server_with_its_elf(guide, image):
    directory = f"build/app-{image}"
    if image.startswith("qemu-"):
        server = f"west build -d {directory} -t debugserver_qemu"
        port = 1234
    else:
        server = f"west debugserver -d {directory} -r pyocd --no-rebuild"
        port = 3333
    debugger = _section(guide, "4.6 Debugger")
    heading = re.search(rf"^\*\*[^*\n]*`{re.escape(image)}`[^*\n]*\*\*", debugger, re.M)
    assert heading, f"missing connection instructions for {image}"
    block = _code_blocks(debugger[heading.end():])[0]
    commands = [line.strip() for line in block.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    assert server in commands, f"missing server for {image}"
    client_index = commands.index(server) + 1
    assert client_index < len(commands), f"missing client for {image}"
    gdb = "$ZEPHYR_SDK_INSTALL_DIR/gnu/arm-zephyr-eabi/bin/arm-zephyr-eabi-gdb"
    assert shlex.split(commands[client_index]) == [gdb, f"{directory}/zephyr/zephyr.elf", "-ex",
                                                   f"target remote :{port}"]


def test_guide_preserves_flashed_elf_on_attach(guide):
    commands = [shlex.split(line) for block in _code_blocks(guide) for line in block.splitlines()
                if line.startswith("west attach ")]
    images = set()
    for cmd in commands:
        assert "--no-rebuild" in cmd and "--rebuild" not in cmd, cmd
        image = cmd[cmd.index("-d") + 1]
        images.add(image)
        if image == "build/app-frdm-mcuboot":
            assert cmd[cmd.index("--domain") + 1] == "app"
    assert images == {"build/app-frdm-mcuboot", "build/app-frdm", "build/app-frdm-stream"}


def _manual_vcom_blocks(guide):
    section = _section(guide, "3.3 Stream path: the same clip from the host")
    blocks = [b for b in _code_blocks(section) if b.startswith("# (board) manual VCOM")]
    assert len(blocks) == 2, "expected a VCOM log terminal and a sender terminal"
    return blocks


def test_guide_sends_on_the_logged_vcom_without_rebooting(guide):
    blocks = _manual_vcom_blocks(guide)
    capture, send = blocks
    lookup = "port=$(. scripts/lib/vcom.sh && kws_vcom_port)"
    for block in blocks:
        assert lookup in block.splitlines()
        assert not re.search(r"board-test\.sh|flash\.sh|\b(reset|west|pyocd|LinkServer)\b", block)
    overlay = ROOT / "app/boards/frdm_mcxn947_mcxn947_cpu0_stream_vcom.overlay"
    baud = re.search(r"current-speed\s*=\s*<(\d+)>", overlay.read_text()).group(1)
    assert f'with serial.Serial(sys.argv[1], {baud}) as console:' in capture.splitlines()
    assert '"$port"' in capture and '| tee run-before.log' in capture
    command = next(line for line in send.splitlines() if line.startswith("(cd host && "))
    argv = shlex.split(command.removeprefix("(cd host && ").removesuffix(")"))
    assert argv[:3] == ["python", "-m", "kwshost"]
    args = cli.build_parser().parse_args(argv[3:])
    assert (args.cmd, args.port, args.baud, args.clip, args.rate) == (
        "send", "$port", int(baud), "../app/audio/clip.bin", 2.0)


def test_vcom_logger_keeps_reports_across_idle_reads(guide, tmp_path, monkeypatch):
    capture, _ = _manual_vcom_blocks(guide)
    lookup = "port=$(. scripts/lib/vcom.sh && kws_vcom_port)"
    assert lookup in capture.splitlines()
    command = capture.replace(lookup, 'port="$1"')
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"])
    log = tmp_path / "run-before.log"
    master, slave = os.openpty()
    with os.fdopen(master, "wb", buffering=0) as board, os.fdopen(slave, "rb") as tty:
        port = os.ttyname(tty.fileno())
        with subprocess.Popen(["bash", "-c", command, "capture", port], cwd=tmp_path,
                              stdout=subprocess.DEVNULL, process_group=0) as logger:
            def wait_for(line, repeat=False):
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    assert logger.poll() is None, "VCOM logger exited between reports"
                    if log.exists() and line in log.read_bytes():
                        return
                    if repeat:  # Opening the port can discard bytes received before the reader is ready.
                        board.write(line)
                    time.sleep(0.01)
                pytest.fail(f"VCOM log is missing {line!r}")

            try:
                wait_for(b"KWS I stream=ready\r\n", repeat=True)
                reports = [b"KWS R w=0\r\n", b"KWS S rx=10\r\n", b"KWS S rx=20\r\n"]
                with cli._open_port(port, 921600) as sender:
                    for report in reports[:2]:
                        sender.write(b"\x01\x00")
                        board.write(report)
                        wait_for(report)
                board.write(reports[-1])
                wait_for(reports[-1])
                assert log.read_bytes().endswith(b"".join(reports))
            finally:
                if logger.poll() is None:
                    os.killpg(logger.pid, signal.SIGTERM)


def test_guide_repository_paths_exist(guide):
    assert not path_problems(guide), path_problems(guide)


def test_guide_host_commands_exist(guide, repo):
    assert not host_command_problems(guide, repo), host_command_problems(guide, repo)
    assert cli.CHECK_INCOMPLETE_RC == 3


def test_guide_board_tests_exist(guide, repo):
    assert not board_test_problems(guide, repo), board_test_problems(guide, repo)


@pytest.mark.parametrize("prefixes", [("kws ",), ("print ", "watch ", "break ", "tbreak ", "dprintf ")],
                         ids=["firmware-console", "gdb"])
def test_literal_commands_have_no_trailing_annotations(guide, prefixes):
    lines = [line.strip() for block in _code_blocks(guide) for line in block.splitlines()
             if line.strip().startswith(prefixes)]
    assert lines, "expected literal commands in the guide"
    assert not [line for line in lines if re.search(r"\s+#", line)]


def test_guide_gdb_variables_exist(guide, repo):
    cmds = _gdb_commands(guide)
    assert len(cmds) >= 20 and any(c.startswith("break kws_sched_decide if") for _, c in cmds), cmds
    assert not gdb_expression_problems(guide, repo), gdb_expression_problems(guide, repo)


def test_guide_pipeline_functions_exist(guide, repo):
    assert not pipeline_problems(guide, repo), pipeline_problems(guide, repo)


def test_guide_names_in_backticks_exist(guide, repo):
    assert not mention_problems(guide, repo), mention_problems(guide, repo)


def test_guide_script_options_exist(guide, repo):
    assert not script_option_problems(guide, repo), script_option_problems(guide, repo)


def test_guide_board_only_commands_are_marked(guide):
    assert not mark_problems(guide), mark_problems(guide)


# --- each check catches what it is for -------------------------------------------------------------------------


def _swap(text: str, old: str, new: str) -> str:
    assert old in text, f"mutation target {old!r} not in the text"
    return text.replace(old, new)


def test_a_renamed_symbol_fails(guide, repo):
    bad = _swap(guide, "| `kws_ring_produce_begin`, `kws_ring_produce_commit`, `kws_ring_produce_drop` |",
                "| `kws_ring_produce_begin`, `kws_ring_produce_commit`, `kws_ring_drop_frame` |")
    assert any("kws_ring_drop_frame" in p for p in symbol_problems(bad, repo))


def test_a_symbol_in_the_wrong_file_fails(guide, repo):
    bad = _swap(guide, "| `rx_ovr` | static `atomic_t` | `app/src/producer_stream.c` |",
                "| `rx_ovr` | static `atomic_t` | `app/src/consumer.c` |")
    assert any("rx_ovr" in p for p in symbol_problems(bad, repo))


def test_a_renamed_source_symbol_fails(guide, repo):
    src = dict(repo)
    src["app/src/report.c"] = _swap(repo["app/src/report.c"], "static uint32_t report_lost;",
                                    "static uint32_t report_dropped;")
    assert any("report_lost" in p for p in symbol_problems(guide, src))


def test_a_wrong_qualified_static_fails(guide, repo):
    bad = _swap(guide, "'producer_timer.c'::seq", "'producer_timer.c'::next_seq")
    assert any("next_seq" in p for p in qualified_problems(bad, repo))


def test_a_renamed_breakpoint_function_fails(guide, repo):
    bad = _swap(guide, "break kws_sched_decide if", "break kws_sched_choose if")
    assert any("kws_sched_choose" in p for p in gdb_function_problems(bad, repo))


def test_a_renamed_field_fails(guide, repo):
    bad = _swap(guide, "kws_ring.drop_last_seq", "kws_ring.drop_newest_seq")
    assert any("drop_newest_seq" in p for p in field_problems(bad, repo))
    bad = _swap(guide, "s->skip_backlog", "s->backlog_limit")
    assert any("backlog_limit" in p for p in field_problems(bad, repo))


def test_a_removed_shell_command_fails(guide, repo):
    src = dict(repo)
    src["app/src/shell_cmds.c"] = _swap(
        repo["app/src/shell_cmds.c"],
        'SHELL_CMD_ARG(inject, NULL, "<ms> extra delay after each inference", cmd_inject, 2, 0),', "")
    assert any("kws inject" in p for p in shell_problems(guide, src))


def test_a_renamed_console_field_fails(guide, repo):
    bad = _swap(guide, "| `rep_lost` |", "| `report_lost_lines` |")
    assert any("report_lost_lines" in p for p in console_field_problems(bad, repo))
    bad = _swap(guide, "| `t_last` |", "| `t_frame` |")
    assert any("t_frame" in p for p in console_field_problems(bad, repo))
    bad = _swap(guide, "`slots=`", "`ring=`")
    assert any("ring=" in p for p in console_field_problems(bad, repo))


def test_a_removed_s_field_in_the_source_fails(guide, repo):
    src = dict(repo)
    src["app/src/report.c"] = _swap(repo["app/src/report.c"], "rep_lost=%u ", "")
    assert any("rep_lost" in p for p in console_field_problems(guide, src))


def test_a_wrong_kconfig_option_fails(guide, repo):
    bad = _swap(guide, "CONFIG_KWS_STATS_EVERY", "CONFIG_KWS_STATS_PERIOD")
    assert kconfig_problems(bad, repo) == ["CONFIG_KWS_STATS_PERIOD: not in app/Kconfig"]


def test_a_wrong_build_target_fails(guide, repo):
    bad = _swap(guide, "bash scripts/build.sh frdm-stream`", "bash scripts/build.sh frdm-cdc`")
    assert any("frdm-cdc" in p for p in build_target_problems(bad, repo))


def test_a_wrong_path_fails(guide):
    bad = _swap(guide, "scripts/lib/vcom.sh", "scripts/lib/console.sh")
    assert path_problems(bad) == ["scripts/lib/console.sh: no such path"]


def test_a_wrong_host_command_fails(guide, repo):
    bad = _swap(guide, "python -m kwshost report --log", "python -m kwshost summary --log")
    assert any("kwshost summary" in p for p in host_command_problems(bad, repo))
    bad = _swap(guide, "--rate 2.0 --loops 5", "--rate 2.0 --repeat 5")
    assert any("--repeat" in p for p in host_command_problems(bad, repo))
    bad = _swap(guide, "3 `CHECK INCOMPLETE`", "2 `CHECK INCOMPLETE`")
    assert any("CHECK INCOMPLETE" in p for p in host_command_problems(bad, repo))


def test_a_wrong_board_test_fails(guide, repo):
    bad = _swap(guide, "-k test_stream_2x", "-k test_stream_3x")
    assert any("test_stream_3x" in p for p in board_test_problems(bad, repo))


def test_an_unmarked_board_command_fails(guide):
    bad = _swap(guide, "# (board) flash, then debug\n", "# (QEMU) flash, then debug\n")
    assert any("west debug" in p for p in mark_problems(bad))
    bad = _swap(guide, "# (QEMU) QEMU starts halted", "# (QEMU) QEMU starts halted\nwest debug -d build/app-frdm")
    assert any("west debug" in p for p in mark_problems(bad))


def test_a_renamed_breakpoint_parameter_fails(guide, repo):
    src = dict(repo)
    src["lib/kwscore/src/sched.c"] = _swap(repo["lib/kwscore/src/sched.c"], "uint32_t full, uint32_t backlog,",
                                           "uint32_t full, uint32_t level,")
    assert any("backlog" in p for p in gdb_expression_problems(guide, src))
    bad = _swap(guide, ',seq,r->drop`', ',frame_seq,r->drop`')
    assert any("frame_seq" in p for p in gdb_expression_problems(bad, repo))


def test_unrelated_static_cannot_supply_a_breakpoint_parameter(guide, repo):
    # seq is also a static in producer_timer.c. Renaming ring.c's parameter must invalidate all three uses.
    path = "lib/kwscore/src/ring.c"
    definition = re.search(r"\bkws_ring_produce_drop\s*\([^)]*\)\s*\{.*?^\}", repo[path], re.S | re.M)
    assert definition, "missing kws_ring_produce_drop definition"
    renamed = re.sub(r"\bseq\b", "frame_number", definition.group())
    src = {**repo, path: _swap(repo[path], definition.group(), renamed)}
    problems = gdb_expression_problems(guide, src)
    for command in ("dprintf kws_ring_produce_drop,", "print seq`", "break kws_ring_produce_drop if seq =="):
        assert any(command in p for p in problems), (command, problems)


def test_dprintf_checks_parameters_of_its_own_target(guide, repo):
    bad = _swap(guide, "dprintf kws_ring_produce_drop,", "dprintf kws_ring_produce_commit,")
    assert any("dprintf kws_ring_produce_commit," in p and "`: seq " in p
               for p in gdb_expression_problems(bad, repo))


def test_a_wrong_watch_or_print_variable_fails(guide, repo):
    bad = _swap(guide, "`watch report_lost`", "`watch report_dropped`")
    assert any("report_dropped" in p for p in gdb_expression_problems(bad, repo))
    bad = _swap(guide, "print inject_ms\n", "print inject_delay\n")
    assert any("inject_delay" in p for p in gdb_expression_problems(bad, repo))
    src = dict(repo)
    src["app/src/report.c"] = _swap(repo["app/src/report.c"], "K_MSGQ_DEFINE(report_q,", "K_MSGQ_DEFINE(rep_q,")
    assert any("report_q" in p for p in gdb_expression_problems(guide, src))


def test_a_renamed_pipeline_function_fails(guide, repo):
    bad = _swap(guide, "stream() -> kws_wire_rx_feed()", "stream() -> kws_wire_feed()")
    assert any("kws_wire_feed" in p for p in pipeline_problems(bad, repo))
    bad = _swap(guide, "| `post`, `app/src/report.c` |", "| `post_msg`, `app/src/report.c` |")
    assert any("post_msg" in p for p in pipeline_problems(bad, repo))


def test_a_wrong_name_in_backticks_fails(guide, repo):
    bad = _swap(guide, "| `rx_ovr` (S line) |", "| `rx_overflow` (S line) |")
    assert any("rx_overflow" in p for p in mention_problems(bad, repo))
    bad = _swap(guide, "(`check_accounting` in", "(`check_rules` in")
    assert any("check_rules" in p for p in mention_problems(bad, repo))
    assert "KWS_FRAME_F_STREAM" in repo["lib/kwscore/include/kws/ring.h"]
    src = {rel: text.replace("KWS_FRAME_F_STREAM", "KWS_FRAME_FLAG_STREAM") for rel, text in repo.items()}
    assert any("KWS_FRAME_F_STREAM" in p for p in mention_problems(guide, src))


def test_a_wrong_script_option_fails(guide, repo):
    bad = _swap(guide, "--stream-transport vcom", "--transport vcom")
    assert any("--transport" in p for p in script_option_problems(bad, repo))
    bad = _swap(guide, "pass `-r linkserver`", "pass `--runner linkserver`")
    assert any("--runner" in p for p in script_option_problems(bad, repo))
    src = dict(repo)
    src["tests/board/conftest.py"] = _swap(repo["tests/board/conftest.py"], '"--stream-transport"', '"--stream-link"')
    assert any("--stream-transport" in p for p in script_option_problems(guide, src))
    bad = _swap(guide, "&& kws_vcom_port)", "&& kws_vcom)")
    assert any("kws_vcom" in p for p in script_option_problems(bad, repo))
