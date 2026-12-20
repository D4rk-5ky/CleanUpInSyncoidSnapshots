#!/usr/bin/env python3
"""Stand-in ``zfs`` command used by the normal test suite (not a test module).

It runs as a real child process, so the application's real ``subprocess`` path,
argument lists, exit codes and stderr handling are exercised. It models only the
``zfs list`` and ``zfs destroy`` forms the application uses, with the documented
OpenZFS 2.x semantics (zfs-list(8)):

* ``zfs list -t snapshot DATASET`` lists only DATASET's own snapshots;
  ``-r`` adds every descendant, ``-d N`` limits the depth.
* ``zfs list -t filesystem,volume -r DATASET`` lists DATASET and its descendants.
* A dataset that does not exist prints the real OpenZFS diagnostic
  ``cannot open 'NAME': dataset does not exist`` and exits 1.

State lives in the JSON file named by ``FAKE_ZFS_STATE``:
``{"datasets": ["pool/a", ...], "snapshots": ["pool/a@snap", ...]}``. Every
invocation is appended as a JSON line to ``FAKE_ZFS_STATE + ".calls"``.
Optional ``"held": [snapshot, ...]`` makes ``zfs destroy`` refuse those snapshots with
the real OpenZFS "it's being held" diagnostic; ``"destroy_fails"`` refuses with
"permission denied".
"""

import json
import os
import sys


def depth_of(name: str) -> int:
    return name.count("/")


def descendants(datasets, root, max_depth):
    out = []
    for name in datasets:
        if name == root or name.startswith(root + "/"):
            if max_depth is None or depth_of(name) - depth_of(root) <= max_depth:
                out.append(name)
    return out


def main(argv) -> int:
    state_path = os.environ["FAKE_ZFS_STATE"]
    with open(state_path, encoding="utf-8") as handle:
        state = json.load(handle)
    with open(state_path + ".calls", "a", encoding="utf-8") as handle:
        handle.write(json.dumps(argv) + "\n")
    datasets = sorted(state.get("datasets", []))
    snapshots = list(state.get("snapshots", []))

    if not argv:
        print("missing command", file=sys.stderr)
        return 2
    command, rest = argv[0], argv[1:]

    if command == "destroy":
        if len(rest) != 1 or "@" not in rest[0]:
            print(f"fake zfs: unsupported destroy form: {rest}", file=sys.stderr)
            return 2
        target = rest[0]
        if target not in snapshots:
            print(f"could not find any snapshots to destroy; check snapshot names.", file=sys.stderr)
            return 1
        if target in state.get("held", []):
            # Exact OpenZFS 2.4.1 libzfs text for a snapshot with a user hold.
            print(f"cannot destroy snapshot {target}: it's being held. "
                  f"Run 'zfs holds -r {target}' to see holders.", file=sys.stderr)
            return 1
        if target in state.get("destroy_fails", []):
            print(f"cannot destroy snapshot {target}: permission denied", file=sys.stderr)
            return 1
        snapshots.remove(target)
        state["snapshots"] = snapshots
        with open(state_path, "w", encoding="utf-8") as handle:
            json.dump(state, handle)
        return 0

    if command != "list":
        print(f"fake zfs: unsupported command {command}", file=sys.stderr)
        return 2

    types = ["filesystem", "volume"]
    max_depth = 0
    names = []
    i = 0
    while i < len(rest):
        arg = rest[i]
        if arg == "-H":
            pass
        elif arg == "-r":
            max_depth = None
        elif arg == "-d":
            i += 1
            max_depth = int(rest[i])
        elif arg == "-t":
            i += 1
            types = rest[i].split(",")
        elif arg == "-o":
            i += 1
            if rest[i] != "name":
                print(f"fake zfs: unsupported property list {rest[i]}", file=sys.stderr)
                return 2
        elif arg.startswith("-"):
            print(f"invalid option '{arg[1:]}'", file=sys.stderr)
            return 2
        else:
            names.append(arg)
        i += 1

    lines = []
    for name in names:
        if "@" in name or name not in datasets:
            print(f"cannot open '{name}': dataset does not exist", file=sys.stderr)
            return 1
        want_datasets = bool({"filesystem", "fs", "volume", "vol", "all"} & set(types))
        want_snapshots = bool({"snapshot", "snap", "all"} & set(types))
        for ds in descendants(datasets, name, max_depth):
            if want_datasets:
                lines.append(ds)
            if want_snapshots:
                lines.extend(s for s in snapshots if s.split("@", 1)[0] == ds)
    for line in lines:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
