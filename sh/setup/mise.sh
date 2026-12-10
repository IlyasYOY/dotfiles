#!/usr/bin/env bash

setup_mise_config() {
    local source_file="$DOTFILES_DIR/config/mise.toml"
    local config_dir="${MISE_CONFIG_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/mise}/conf.d"
    local destination="$config_dir/ilyasyoy.toml"
    local marker temporary
    if [[ -L "$destination" ]]; then
        error "Expected a managed file at $destination"
        return 1
    fi
    if [[ -e "$destination" ]]; then
        if ! IFS= read -r marker < "$destination" || [[ "$marker" != '# Managed by dotfiles.' ]]; then
            error "Expected a managed file at $destination"
            return 1
        fi
        if cmp -s "$source_file" "$destination"; then
            return 0
        fi
    fi
    mkdir -p -- "$config_dir" || return 1
    temporary=$(mktemp "$destination.XXXXXXXX") || return 1
    if ! cat "$source_file" > "$temporary" || ! mv -f -- "$temporary" "$destination"; then
        rm -f -- "$temporary"
        return 1
    fi
}

setup_mise_profiles() {
    local executable
    executable=$(command -v mise) || return 1
    python3 - "${1:-${ZDOTDIR:-$HOME}/.zshrc}" "${2:-${ZDOTDIR:-$HOME}/.zprofile}" "$executable" <<'PY'
from contextlib import ExitStack
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile


def remove_block(lines, name):
    start, end = (f"## {boundary} ilyasyoy {name} ##" for boundary in ("start", "end"))
    if start not in lines and end not in lines:
        return None
    if lines.count(start) != 1 or lines.count(end) != 1 or lines.index(start) > lines.index(end):
        raise SystemExit(f"Incomplete or duplicate managed block: {name}")
    index = lines.index(start)
    del lines[index:lines.index(end) + 1]
    return index


def render(original, name, activation, legacy=()):
    lines = original.splitlines()
    for block in legacy:
        remove_block(lines, block)
    index = remove_block(lines, name)
    if index is None:
        index = len(lines)
    lines[index:index] = [
        f"## start ilyasyoy {name} ##",
        *activation.splitlines(),
        f"## end ilyasyoy {name} ##",
    ]
    return "\n".join(lines) + "\n"


executable = shlex.quote(sys.argv[3])
executable_dir = shlex.quote(f":{Path(sys.argv[3]).parent}:")
interactive = f'if [[ -x {executable} ]]; then eval "$({executable} activate zsh)"; fi'
shims = f'''if [[ -x {executable} ]]; then
    if [[ ! -v MISE_DATA_DIR && ! -v MISE_SHIMS_DIR && ! -v XDG_DATA_HOME \\
        && ! -v MISE_CONFIG_DIR && ! -v XDG_CONFIG_HOME \\
        && ! -v MISE_GLOBAL_CONFIG_FILE && ! -v MISE_GLOBAL_CONFIG_ROOT \\
        && ! -v MISE_SYSTEM_CONFIG_FILE && ! -v MISE_SYSTEM_CONFIG_DIR && ! -v MISE_SYSTEM_DIR \\
        && ! -v MISE_DEFAULT_CONFIG_FILENAME && ! -v MISE_OVERRIDE_CONFIG_FILENAMES \\
        && ! -e /etc/mise && -d "$HOME/.local/share/mise/shims" \\
        && ":${{PATH-}}:" == *{executable_dir}* ]] && () {{
        # Let mise resolve shims for any configuration beyond the managed defaults.
        emulate -L zsh
        local config content
        for config in "$HOME"/.config/mise/{{,conf.d/}}*.toml(N); do
            [[ $config == "$HOME/.config/mise/conf.d/ilyasyoy.toml" && -f $config && -r $config ]] || return 1
            content=$(<"$config") || return 1
            [[ $content != *shims_dir* && $content != *\\\\* ]] || return 1
        done
    }}; then
        if [[ "${{PATH%%:*}}" != "$HOME/.local/share/mise/shims" ]]; then
            export PATH="$HOME/.local/share/mise/shims:$PATH"
        fi
    else
        eval "$({executable} activate zsh --shims)"
    fi
fi'''
profiles = [
    (Path(sys.argv[1]).resolve(), "mise config", interactive, ("sdkman config", "fnm config", "gvm config")),
    (Path(sys.argv[2]).resolve(), "mise shims", shims, ()),
]
if profiles[0][0] == profiles[1][0]:
    raise SystemExit("The Zsh interactive and login profiles need distinct files")

with ExitStack() as cleanup:
    replacements = []
    for path, name, activation, legacy in profiles:
        original = path.read_text() if path.exists() else ""
        updated = render(original, name, activation, legacy)
        if updated == original:
            continue
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.mise-", delete=False) as staged:
            temporary = Path(staged.name)
        cleanup.callback(temporary.unlink, missing_ok=True)
        if path.exists():
            subprocess.run(["/bin/cp", "-p", path, temporary], check=True)
        temporary.write_text(updated)
        subprocess.run(["/bin/zsh", "-n", temporary], check=True)
        replacements.append((temporary, path, original))
    for temporary, path, original in replacements:
        if (path.read_text() if path.exists() else "") != original:
            raise SystemExit(f"Zsh profile changed during setup: {path}")
    for temporary, path, _ in replacements:
        os.replace(temporary, path)
PY
}

setup_mise() {
    info "Configuring mise..."
    MISE_GLOBAL_CONFIG_FILE="$DOTFILES_DIR/config/mise.toml" mise -C "$HOME" install || return 1
    setup_mise_config || return 1
    setup_mise_profiles
}
