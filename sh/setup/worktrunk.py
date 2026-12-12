from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile


STOCK = b'if command -v wt >/dev/null 2>&1; then eval "$(command wt config shell init zsh)"; fi'
START = b"## start ilyasyoy worktrunk ##"
END = b"## end ilyasyoy worktrunk ##"
LEGACY_START = b"## start ilyasyoy worktrunk config ##"
LEGACY_END = b"## end ilyasyoy worktrunk config ##"
CACHE_HEADER = b"# Managed by dotfiles for Worktrunk: "

PROFILE_BLOCK = START + rb'''
if (( ! ${+functions[wt]} && ! ${+aliases[wt]} )); then
    () {
        local executable=${commands[wt]-} fragment identity
        local cache_home=${XDG_CACHE_HOME:-}
        local -A file
        [[ -z ${WORKTRUNK_BIN:-} && -n $executable ]] || return 1
        [[ $cache_home == /* ]] || cache_home="$HOME/.cache"
        local cache=$cache_home/dotfiles/worktrunk.zsh
        executable=${executable:A}
        [[ -O $cache && -f $cache && ! -L $cache && -r $cache && $cache -nt $executable ]] || return 1
        zmodload -F zsh/stat b:zstat && builtin zstat -H file -- "$executable" || return 1
        identity="${file[device]}:${file[inode]}:${file[size]}:${file[mtime]}:${file[ctime]}"
        fragment=$(<"$cache")
        [[ ${fragment%%$'\n'*} == "# Managed by dotfiles for Worktrunk: $executable $identity" ]] || return 1
        eval "$fragment"
    } || {
        ''' + STOCK + rb'''
    }
fi
''' + END + b"\n"


def render_profile(original):
    lines = original.splitlines(keepends=True)
    content = [line.rstrip(b"\r\n") for line in lines]
    markers = [line for line in content if line in (START, END, LEGACY_START, LEGACY_END)]
    if markers:
        if markers not in ([START, END], [LEGACY_START, LEGACY_END]):
            raise SystemExit("Incomplete or duplicate managed Worktrunk block")
        start, end = map(content.index, markers)
        return b"".join(lines[:start]) + PROFILE_BLOCK + b"".join(lines[end + 1:])

    if content.count(STOCK) == 1:
        index = content.index(STOCK)
        return b"".join(lines[:index]) + PROFILE_BLOCK + b"".join(lines[index + 1:])

    # Leave other explicit initializers and ambiguous duplicate stock lines in place.
    if any(re.search(rb"\b(?:wt|worktrunk)\s+config\s+shell\s+init\b", line)
           for line in content if not line.lstrip().startswith(b"#")):
        return original

    separator = b"\n" if original and not original.endswith(b"\n") else b""
    return original + separator + PROFILE_BLOCK


@contextmanager
def stage_zsh(path, content, *, preserve_mode=False):
    with NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as file:
        staged = Path(file.name)
    try:
        if preserve_mode and path.exists():
            subprocess.run(["/bin/cp", "-p", path, staged], check=True)
        staged.write_bytes(content)
        subprocess.run(["/bin/zsh", "-n", staged], check=True)
        yield staged
    finally:
        staged.unlink(missing_ok=True)


def executable_identity(path):
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def main(executable, profile, cache):
    executable = Path(executable).resolve(strict=True)
    profile_link = Path(profile)
    profile = profile_link.resolve()
    cache = Path(cache)
    if cache.is_symlink() or (cache.exists() and not cache.is_file()):
        raise SystemExit(f"Expected a managed file at {cache}")

    original = profile.read_bytes() if profile.exists() else b""
    updated = render_profile(original)
    identity = executable_identity(executable)
    integration = subprocess.check_output([executable, "config", "shell", "init", "zsh"])
    if not integration.strip():
        raise SystemExit("Worktrunk did not produce a shell integration")

    if cache.exists():
        existing = cache.read_bytes()
        # The old Zsh block used only the resolved binary path as its marker.
        # Require the entire generated wrapper to match before replacing it.
        legacy = b"# " + os.fsencode(executable) + b"\n" + integration.rstrip(b"\n") + b"\n"
        if not existing.startswith(CACHE_HEADER) and existing != legacy:
            raise SystemExit(f"Expected a managed file at {cache}")

    cache.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    device, inode, size, mtime, ctime = identity
    fingerprint = f"{device}:{inode}:{size}:{mtime // 10**9}:{ctime // 10**9}"
    header = CACHE_HEADER + os.fsencode(executable) + b" " + fingerprint.encode()
    fragment = header + b"\n" + integration
    with ExitStack() as cleanup:
        staged_cache = cleanup.enter_context(stage_zsh(cache, fragment))
        staged_profile = None
        if updated != original:
            profile.parent.mkdir(parents=True, exist_ok=True)
            staged_profile = cleanup.enter_context(stage_zsh(profile, updated, preserve_mode=True))
            current = profile.read_bytes() if profile.exists() else b""
            if profile_link.resolve() != profile or current != original:
                raise SystemExit(f"Zsh profile changed during setup: {profile}")

        if executable_identity(executable) != identity:
            raise SystemExit(f"Worktrunk executable changed during setup: {executable}")
        os.replace(staged_cache, cache)
        if staged_profile is not None:
            os.replace(staged_profile, profile)


if __name__ == "__main__":
    main(*sys.argv[1:])
