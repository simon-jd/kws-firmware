#!/usr/bin/env bash
# Absolute flash address of the audio partition in a build directory's zephyr.dts.
#   bash scripts/lib/clip_addr.sh <build dir>
# Sysbuild: <dir>/app/zephyr/zephyr.dts (this one wins when both trees exist).
# Plain:    <dir>/zephyr/zephyr.dts.
# The node is the label audio_partition, property label "audio".
#
# The partition reg is an offset into its flash. When the node sits in a
# fixed-partitions node — compatible "fixed-partitions", or the partitions
# node placed directly under a flash node, which is how this board's tree is
# written — the parent flash node's base is added. The MCXN947 internal flash
# starts at 0, so that base does not change the offset: the shipped layout
# prints 0x194000. A missing devicetree or partition exits non-zero and writes
# the reason to stderr.
kws_clip_addr() {
  local dir="$1"
  local lib root py
  lib=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd) || return 1
  root=$(cd "$lib/../.." && pwd) || return 1
  py="$root/.venv/bin/python"
  if [ ! -x "$py" ]; then
    echo "clip address: no interpreter at .venv/bin/python" >&2
    return 1
  fi
  "$py" - "$dir" <<'PY'
import re
import sys
from pathlib import Path


def die(msg):
    sys.stderr.write(msg.rstrip() + "\n")
    raise SystemExit(1)


def find_dts(build):
    sysbuild = build / "app" / "zephyr" / "zephyr.dts"
    plain = build / "zephyr" / "zephyr.dts"
    # The application image in a sysbuild tree is under app/. Prefer that file.
    if sysbuild.is_file():
        return sysbuild
    if plain.is_file():
        return plain
    die(
        f"no zephyr.dts in {build} "
        "(looked for app/zephyr/zephyr.dts and zephyr/zephyr.dts); build it first"
    )


def strip_comments(text):
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


class Node:
    def __init__(self, labels, name, parent):
        self.labels = labels
        self.name = name
        self.parent = parent
        self.props = {}
        self.children = []


def split_labels(header):
    labels = []
    rest = header.strip()
    while True:
        match = re.match(r"([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$", rest, re.S)
        if not match:
            return labels, rest
        labels.append(match.group(1))
        rest = match.group(2).strip()


def parse_tree(text):
    text = strip_comments(text)
    root = Node([], "", None)
    stack = [root]
    i, n = 0, len(text)

    def skip():
        nonlocal i
        while i < n and text[i].isspace():
            i += 1

    while True:
        skip()
        if i >= n:
            break
        if text[i] == "}":
            i += 1
            skip()
            if i < n and text[i] == ";":
                i += 1
            if len(stack) > 1:
                stack.pop()
            continue
        angle = 0
        in_str = False
        j = i
        kind = None
        while j < n:
            c = text[j]
            if in_str:
                if c == "\\":
                    j += 2
                    continue
                if c == '"':
                    in_str = False
                j += 1
                continue
            if c == '"':
                in_str = True
                j += 1
                continue
            if c == "<":
                angle += 1
            elif c == ">":
                angle = max(0, angle - 1)
            elif angle == 0 and c == "{":
                kind = "node"
                break
            elif angle == 0 and c == ";":
                kind = "prop"
                break
            elif angle == 0 and c == "}":
                kind = "end"
                break
            j += 1
        if kind is None:
            break
        if kind == "end":
            i = j
            continue
        header = text[i:j].strip()
        if kind == "node":
            labels, name = split_labels(header)
            node = Node(labels, name, stack[-1])
            stack[-1].children.append(node)
            stack.append(node)
            i = j + 1
            continue
        if header:
            if "=" in header:
                key, value = header.split("=", 1)
                stack[-1].props[key.strip()] = value.strip()
            else:
                stack[-1].props[header] = True
        i = j + 1
    return root


def first_cell(value):
    if not isinstance(value, str):
        return None
    match = re.search(r"<\s*(0x[0-9a-fA-F]+|\d+)", value)
    return int(match.group(1), 0) if match else None


def quoted(value):
    if not isinstance(value, str):
        return None
    match = re.search(r'"([^"]*)"', value)
    return match.group(1) if match else None


def walk(node):
    yield node
    for child in node.children:
        yield from walk(child)


def is_flash(node):
    comp = node.props.get("compatible", "")
    if isinstance(comp, str) and "soc-nv-flash" in comp:
        return True
    return node.name.split("@", 1)[0] == "flash"


def is_fixed_partitions(node):
    """A fixed-partitions node, including this board's unmarked partitions node.

    Zephyr's binding uses compatible = "fixed-partitions". The MCXN947 internal
    flash instead has a partitions node directly under the flash and no compatible
    string. Both hold offsets from the parent flash, so both count.
    """
    comp = node.props.get("compatible", "")
    if isinstance(comp, str) and "fixed-partitions" in comp:
        return True
    if node.name.split("@", 1)[0] != "partitions":
        return False
    return node.parent is not None and is_flash(node.parent)


def flash_base(node):
    """Parent flash base, or 0 when the partition is not under a fixed-partitions node.

    The base is added only then. Zero (the MCXN947 internal flash) leaves the
    partition offset unchanged.
    """
    parent = node.parent
    while parent is not None:
        if is_fixed_partitions(parent):
            flash = parent.parent
            if flash is None:
                return 0
            return first_cell(flash.props.get("reg")) or 0
        parent = parent.parent
    return 0


def find_audio(root, dts):
    nodes = list(walk(root))
    labelled = [n for n in nodes if "audio_partition" in n.labels]
    if len(labelled) > 1:
        die(f"more than one audio_partition node in {dts}")
    if len(labelled) == 1:
        return labelled[0]
    by_prop = [n for n in nodes if quoted(n.props.get("label")) == "audio"]
    if len(by_prop) == 1:
        return by_prop[0]
    if len(by_prop) > 1:
        die(f'more than one partition with label "audio" in {dts}')
    die(f'no audio partition (node label audio_partition, label "audio") in {dts}')


def main():
    if len(sys.argv) != 2:
        die("usage: clip_addr.sh <build dir>")
    build = Path(sys.argv[1])
    dts = find_dts(build)
    try:
        text = dts.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        die(f"cannot read {dts}: {exc}")
    audio = find_audio(parse_tree(text), dts)
    offset = first_cell(audio.props.get("reg"))
    if offset is None:
        die(f"audio partition in {dts} has no reg address")
    sys.stdout.write(f"0x{offset + flash_base(audio):x}\n")


if __name__ == "__main__":
    main()
PY
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  set -uo pipefail
  if [ $# -ne 1 ]; then
    echo "usage: clip_addr.sh <build dir>" >&2
    exit 2
  fi
  kws_clip_addr "$1"
fi
