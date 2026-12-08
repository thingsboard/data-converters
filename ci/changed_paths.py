import sys
from dataclasses import dataclass, field

SYMLINK_MODE = "120000"
DELETED_MODE = "000000"


@dataclass(frozen=True)
class Change:
    path: str
    new_mode: str
    deleted: bool


@dataclass
class Classified:
    control_chars: list[str] = field(default_factory=list)
    outside: list[str] = field(default_factory=list)
    symlinks: list[str] = field(default_factory=list)
    converter_dirs: set[str] = field(default_factory=set)


def parse_raw_diff(raw: bytes) -> list[Change]:
    # With -z each record is ":<modes, shas, status>" NUL "<path>" NUL.
    parts = raw.split(b"\0")
    if parts and parts[-1] == b"":
        parts.pop()
    if len(parts) % 2:
        raise ValueError("Malformed git raw diff: truncated record")
    changes = []
    for i in range(0, len(parts), 2):
        meta_text = parts[i].decode("utf-8")
        meta = meta_text[1:].split()
        if not meta_text.startswith(":") or len(meta) < 5:
            raise ValueError("Malformed git raw diff: bad record header %r" % meta_text)
        new_mode = meta[1]
        changes.append(Change(parts[i + 1].decode("utf-8"), new_mode, new_mode == DELETED_MODE))
    return changes


def has_control_char(path: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in path)


def classify(changes: list[Change]) -> Classified:
    result = Classified()
    for change in changes:
        # First, so that no later message prints a raw control character.
        if has_control_char(change.path):
            result.control_chars.append(change.path)
            continue
        segments = change.path.split("/")
        if segments[0] != "VENDORS":
            result.outside.append(change.path)
            continue
        if change.new_mode == SYMLINK_MODE:
            result.symlinks.append(change.path)
        # VENDORS/<vendor>/<model>/<INTEGRATION>/<uplink|downlink>/<file>
        if len(segments) >= 6 and segments[4] in ("uplink", "downlink"):
            result.converter_dirs.add("/".join(segments[:5]))
    return result


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("Usage: changed_paths.py <raw-diff-file> <out-file>")
        return 2
    raw_file, out_file = argv[1], argv[2]
    with open(raw_file, "rb") as f:
        result = classify(parse_raw_diff(f.read()))
    with open(out_file, "w", encoding="utf-8") as f:
        f.writelines(d + "\n" for d in sorted(result.converter_dirs))
    failed = False
    if result.control_chars:
        print("This PR has paths with control characters, which are not allowed: %s. "
              "A maintainer has to review it." % ", ".join(repr(p) for p in result.control_chars))
        failed = True
    if result.outside:
        # A warning, not a failure: these files are never run here, and a maintainer reviews them.
        # % is escaped because GitHub reads it as the start of an escape in a workflow command.
        print("::warning::Files outside VENDORS/ are not checked here, a maintainer reviews them: %s"
              % ", ".join(result.outside).replace("%", "%25"))
    if result.symlinks:
        print("This PR adds symlinks, which are not allowed: %s. A maintainer has to review it."
              % ", ".join(result.symlinks))
        failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
