from __future__ import annotations

import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[1]
# Apple's /usr/bin/make launcher writes xcrun_db into TMPDIR. Resolve the
# underlying tool before testing whether setup itself touches the fake home.
MAKE = (
    subprocess.check_output(["xcrun", "--find", "make"], text=True).strip()
    if sys.platform == "darwin"
    else shutil.which("make")
)


class SetupTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        (self.bin / "make").symlink_to(MAKE)
        self.tmp = self.root / "tmp"
        self.tmp.mkdir()
        self.env = {
            "HOME": str(self.home),
            "PATH": f"{self.bin}:/usr/bin:/bin:/usr/sbin:/sbin",
            "TMPDIR": str(self.tmp),
            "TEST_ROOT": str(self.root),
            "GIT_PARALLEL_JOBS": "2",
        }
        # Never let an unexpected dependency reach the host or the network.
        for command in ("git", "curl", "brew", "sudo", "defaults", "gpgconf",
                        "go", "mise", "wt", "killall"):
            self.stub(command, 'printf "unexpected command: %s\\n" "$0 $*" >&2; exit 97')

    def stub(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/bash\nset -eu\n" + textwrap.dedent(body) + "\n")
        path.chmod(0o755)
        return path

    def shell(self, body, script="helpers.sh"):
        source = ROOT / "sh/setup" / script
        return subprocess.run(
            ["/bin/bash", "--noprofile", "--norc", "-c",
             'source "$1"; is_mac() { return 0; }; ' + body, "bash", str(source)],
            env=self.env, cwd=self.home, capture_output=True, text=True, timeout=30,
        )

    def test_package_failures_are_nonzero(self):
        self.stub("brew", 'case "$1" in shellenv|--version) exit 0;; *) exit 9;; esac')
        for function in ("update_brew", "update_brew_packages", "update_brew_cask_packages"):
            with self.subTest(function=function):
                result = self.shell(f'source "{ROOT}/sh/setup/mac.sh"; {function}')
                self.assertNotEqual(result.returncode, 0, result.stdout)

    def test_parallel_clone_reports_failure_after_all_workers_finish(self):
        self.stub("git", '''
            if [ "$2" = bad ]; then exit 8; fi
            mkdir -p "$3/.git"
        ''')
        result = self.shell('clone_repos_parallel bad "$HOME/bad" good "$HOME/good"')
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertTrue((self.home / "good/.git").is_dir())
        self.assertIn("failed", result.stdout)
        self.assertTrue(list(self.tmp.glob("dotfiles-git-clone.*/*.log")))

    def test_parallel_updates_finish_and_keep_failure_logs(self):
        for name in ("good", "bad"):
            (self.home / name / ".git").mkdir(parents=True)
        self.stub("git", '''
            case "$2" in */bad) exit 8;; esac
            touch "$2/updated"
        ''')
        result = self.shell('update_repos_parallel "$HOME/bad" "$HOME/good"', "update.sh")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertTrue((self.home / "good/updated").exists())
        self.assertTrue(list(self.tmp.glob("dotfiles-git-update.*/*.log")))

    def test_parallel_success_and_invalid_concurrency_fallback(self):
        self.env["GIT_PARALLEL_JOBS"] = "0"
        self.stub("git", 'mkdir -p "$3/.git"')
        result = self.shell('clone_repos_parallel one "$HOME/one" two "$HOME/two"')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.home / "one/.git").exists())
        self.assertTrue((self.home / "two/.git").exists())
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_parallel_worker_without_status_is_a_failure(self):
        self.stub("git", 'kill -TERM "$PPID"; exit 8')
        result = self.shell('clone_repos_parallel bad "$HOME/bad"')
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("failed", result.stdout)
        self.assertTrue(list(self.tmp.glob("dotfiles-git-clone.*")))

    def download(self, body, status=0):
        payload = self.root / "installer"
        payload.write_text(textwrap.dedent(body))
        self.stub("curl", f'cp "$TEST_ROOT/installer" "$4"; exit {status}')

    def test_download_errors_never_execute_partial_or_empty_content(self):
        for body, status in (('touch "$HOME/executed"', 22), ("", 0)):
            with self.subTest(status=status):
                self.download(body, status)
                result = self.shell('run_downloaded_installer https://example.invalid/install bash')
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertFalse((self.home / "executed").exists())
                self.assertEqual(list(self.tmp.iterdir()), [])

    def test_installer_status_arguments_and_cleanup(self):
        self.download('printf "%s\\n" "$@" > "$HOME/arguments"; exit 7')
        result = self.shell('run_downloaded_installer https://example.invalid/install bash "two words" --flag')
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertEqual((self.home / "arguments").read_text(), "two words\n--flag\n")
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_installers_require_artifacts_and_preserve_incomplete_directories(self):
        for function, directory, artifact in (
            ("setup_oh_my_zsh", ".oh-my-zsh", "oh-my-zsh.sh"),
        ):
            with self.subTest(function=function):
                self.download("exit 0")
                result = self.shell(function, "install.sh")
                self.assertNotEqual(result.returncode, 0, result.stdout)
                partial = self.home / directory
                partial.mkdir()
                (partial / "user-data").write_text("keep")
                self.download('touch "$HOME/should-not-download"')
                result = self.shell(function, "install.sh")
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertEqual((partial / "user-data").read_text(), "keep")
                self.assertFalse((self.home / "should-not-download").exists())
                installed = partial / artifact
                installed.parent.mkdir(parents=True, exist_ok=True)
                installed.write_text(":\n")
                result = self.shell(function, "install.sh")
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_oh_my_zsh_preserves_rc_symlink_and_managed_integrations(self):
        rc = self.home / "user.zshrc"
        rc.write_text("export USER_CONFIG=preserved\n")
        (self.home / ".zshrc").symlink_to(rc)
        self.download('''
            test "$1" = --unattended && test "$2" = --keep-zshrc || exit 7
            mkdir -p "$HOME/.oh-my-zsh"
            printf ':\\n' > "$HOME/.oh-my-zsh/oh-my-zsh.sh"
        ''')
        for _ in range(2):
            result = self.shell("setup_oh_my_zsh; setup_shell_rc", "install.sh")
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.home / ".zshrc").is_symlink())
        self.assertIn("export USER_CONFIG=preserved\n", rc.read_text())
        self.assertEqual(rc.read_text().count("/sh/helpers.sh"), 1)

    def test_legacy_shell_sources_are_not_duplicated(self):
        rc = self.home / ".zshrc"
        legacy = "".join(f"source $ILYASYOY_DOTFILES_DIR/sh/{name}.sh\n"
                         for name in ("helpers", "exports", "aliases"))
        rc.write_text(legacy)
        result = self.shell("setup_shell_rc", "install.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(rc.read_text().startswith(legacy))
        for name in ("helpers", "exports", "aliases"):
            self.assertEqual(rc.read_text().count(f"/sh/{name}.sh"), 1)

    def test_load_brew_from_explicit_location_and_check_shellenv(self):
        brew = self.bin / "brew"
        brew.unlink()
        prefix = self.root / "custom prefix"
        prefix.mkdir()
        executable = prefix / "brew"
        executable.write_text('#!/bin/bash\ncase "$1" in shellenv) printf \'export PATH="%s:$PATH"\\n\' "${0%/*}";; --version) exit 0;; esac\n')
        executable.chmod(0o755)
        self.env["BREW_EXECUTABLE"] = str(executable)
        result = self.shell('load_brew "$BREW_EXECUTABLE"; command -v brew')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(executable))
        executable.write_text("#!/bin/bash\nexit 8\n")
        result = self.shell('load_brew "$BREW_EXECUTABLE"')
        self.assertNotEqual(result.returncode, 0)

    def test_homebrew_bootstrap_checks_download_and_load(self):
        # Inject the executable discovery boundary, never probe host installations.
        discover = 'load_mac_brew() { load_brew "$TEST_ROOT/new-brew/brew"; }; '
        (self.bin / "brew").unlink()
        self.download('''
            test "$NONINTERACTIVE" = 1 || exit 9
            mkdir -p "$TEST_ROOT/new-brew"
            cat > "$TEST_ROOT/new-brew/brew" <<'BREW'
#!/bin/bash
case "$1" in
shellenv) printf 'export PATH="%s:$PATH"\\n' "${0%/*}";;
--version) exit 0;;
esac
BREW
            chmod +x "$TEST_ROOT/new-brew/brew"
        ''')
        result = self.shell(discover + "setup_mac_homebrew", "install.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("shellenv", (self.home / ".zshrc").read_text())
        self.stub("curl", "exit 99")
        result = self.shell(discover + "setup_mac_homebrew", "install.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.home / ".zshrc").read_text().count("## start"), 1)
        shutil.rmtree(self.root / "new-brew")
        self.download("exit 0")
        result = self.shell(discover + "setup_mac_homebrew", "install.sh")
        self.assertNotEqual(result.returncode, 0, result.stdout)

    def prepare_pinentry(self):
        prefix = self.root / "pinentry prefix"
        (prefix / "bin").mkdir(parents=True, exist_ok=True)
        executable = prefix / "bin/pinentry-touchid"
        executable.write_text("#!/bin/bash\nexit 0\n")
        executable.chmod(0o755)
        self.stub("brew", 'printf "%s\\n" "$TEST_ROOT/pinentry prefix"')
        self.stub("defaults", "exit 0")
        self.stub("gpgconf", "exit 0")
        return executable

    def test_gnupg_renders_resolved_pinentry_and_migrates_known_link(self):
        executable = self.prepare_pinentry()
        (self.home / ".gnupg").mkdir()
        link = self.home / ".gnupg/gpg-agent.conf"
        link.symlink_to(ROOT / "config/gnupg/gpg-agent.conf")
        for _ in range(2):
            result = self.shell("setup_gnupg", "install.sh")
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(link.readlink(), self.home / ".config/dotfiles/gpg-agent.conf")
        self.assertIn(f"pinentry-program {executable}\n", link.read_text())
        self.assertIn("default-cache-ttl 0\n", link.read_text())
        self.assertIn("max-cache-ttl 0\n", link.read_text())
        self.assertEqual(len(list((self.home / ".gnupg").glob("dotfiles-backup.*/*"))), 1)

    def test_gnupg_preserves_unknown_files_and_links(self):
        self.prepare_pinentry()
        (self.home / ".gnupg").mkdir()
        link = self.home / ".gnupg/gpg-agent.conf"
        for kind in ("file", "symlink"):
            with self.subTest(kind=kind):
                if kind == "file":
                    link.write_text("user config\n")
                else:
                    link.symlink_to(self.home / "missing")
                result = self.shell("setup_gnupg", "install.sh")
                self.assertEqual(result.returncode, 0, result.stderr)
                if kind == "file":
                    self.assertEqual(link.read_text(), "user config\n")
                else:
                    self.assertEqual(link.readlink(), self.home / "missing")
                self.assertFalse((self.home / ".config/dotfiles/gpg-agent.conf").exists())
                link.unlink()

    def test_gnupg_rejects_missing_executable(self):
        executable = self.prepare_pinentry()
        executable.unlink()
        result = self.shell("setup_gnupg", "install.sh")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.home / ".gnupg/gpg-agent.conf").exists())

    def test_gnupg_preserves_unknown_generated_destination(self):
        self.prepare_pinentry()
        generated = self.home / ".config/dotfiles/gpg-agent.conf"
        generated.parent.mkdir(parents=True)
        generated.write_text("not a managed file\n")
        result = self.shell("setup_gnupg", "install.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(generated.read_text(), "not a managed file\n")
        self.assertFalse((self.home / ".gnupg/gpg-agent.conf").exists())

    def test_gnupg_rerenders_when_formula_prefix_changes(self):
        self.prepare_pinentry()
        result = self.shell("setup_gnupg", "install.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        prefix = self.root / "other-prefix"
        (prefix / "bin").mkdir(parents=True)
        executable = prefix / "bin/pinentry-touchid"
        executable.write_text("#!/bin/bash\nexit 0\n")
        executable.chmod(0o755)
        self.stub("brew", 'printf "%s\\n" "$TEST_ROOT/other-prefix"')
        result = self.shell("setup_gnupg", "install.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        content = (self.home / ".gnupg/gpg-agent.conf").read_text()
        self.assertIn(str(executable), content)
        self.assertNotIn("pinentry prefix", content)

    def prepare_flow(self):
        """A complete workstation fixture: no real installers or package managers."""
        checkout = self.root / "dotfiles"
        checkout.mkdir()
        for directory in ("sh", "config"):
            shutil.copytree(ROOT / directory, checkout / directory)
        for name in ("Makefile", "Brewfile.mac", "Brewfile.mac.cask"):
            shutil.copy2(ROOT / name, checkout / name)
        (checkout / ".git").mkdir()
        self.env["TEST_CHECKOUT"] = str(checkout)
        self.prepare_pinentry()
        self.stub("uname", "printf 'Darwin\\n'")
        self.stub("brew", '''
            case "$1" in
            shellenv) printf 'export PATH="%s:$PATH"\\n' "${0%/*}";;
            --version) printf 'Homebrew fixture\\n';;
            --prefix) printf '%s\\n' "$TEST_ROOT/pinentry prefix";;
            update|upgrade) test "${FAIL_OPERATION:-}" != "$1";;
            bundle)
                test "${FAIL_OPERATION:-}" != bundle || exit 8
                while [ "$1" != --file ]; do shift; done
                cat "$2" >> "$TEST_ROOT/installed-packages"
                ;;
            *) exit 97;;
            esac
        ''')
        self.stub("git", '''
            case "$1" in
            ls-files|config) exit 0;;
            clone)
                case "$2" in
                *password-store*) exit 8;;
                *t-invest*) test "${FAIL_OPERATION:-}" != clone || exit 8;;
                esac
                mkdir -p "$3/.git"
                case "$2" in
                *t-invest*)
                    printf 'install:\\n\\tgo install ./cmd/t-invest-mcp\\n\\t@touch "$(HOME)/built-t-invest"\\n' > "$3/Makefile"
                    ;;
                esac
                ;;
            -C)
                test "$3" = pull || exit 97
                if [ "$2" = "$TEST_CHECKOUT" ]; then
                    test "${FAIL_OPERATION:-}" != pull || exit 8
                    printf 'brew "new-dependency"\\n' >> "$2/Brewfile.mac"
                fi
                case "$2" in
                *t-invest*) test "${FAIL_OPERATION:-}" != personal-pull || exit 8;;
                *password-store*) exit 8;;
                esac
                ;;
            *) exit 97;;
            esac
        ''')
        self.stub("curl", '''
            test "${FAIL_OPERATION:-}" != download || exit 22
            case "$2" in
            *ohmyzsh*)
                cat > "$4" <<'INSTALL'
test "$1" = --unattended && test "$2" = --keep-zshrc || exit 8
mkdir -p "$HOME/.oh-my-zsh"
printf ':\\n' > "$HOME/.oh-my-zsh/oh-my-zsh.sh"
if [ ! -e "$HOME/.zshrc" ] && [ ! -L "$HOME/.zshrc" ]; then
    printf '# Oh My Zsh fixture\\n' > "$HOME/.zshrc"
fi
INSTALL
                ;;
            *) exit 97;;
            esac
        ''')
        (self.bin / "mise-go").mkdir()
        self.stub("mise-go/go", 'test "$1" = install; touch "$HOME/built-go"')
        self.stub("go", '''
            printf 'Homebrew Go received mise GOROOT: %s\\n' "${GOROOT-}" >&2
            exit 1
        ''')
        self.stub("wt", '''
            test "$*" = 'config shell init zsh'
            printf 'init\\n' >> "$TEST_ROOT/worktrunk-inits"
            printf 'export WORKTRUNK_STARTED=yes\\n'
        ''')
        self.stub("mise", '''
            case "$*" in
            "-C $HOME install")
                test -f "$MISE_GLOBAL_CONFIG_FILE"
                test "${FAIL_OPERATION:-}" != mise-install
                ;;
            "activate zsh") printf 'export MISE_STARTED=yes\\n';;
            "activate zsh --shims") printf 'export MISE_SHIMS_STARTED=yes\\n';;
            "exec -- "*)
                shift 2
                test -f "${XDG_CONFIG_HOME:-$HOME/.config}/mise/conf.d/ilyasyoy.toml"
                mise_bin="$TEST_ROOT/bin/mise-go"
                export GOROOT="$mise_bin"
                if [ "$1" = go ]; then
                    shift
                    exec "$mise_bin/go" "$@"
                fi
                if [ "${MISE_ACTIVATE_AGGRESSIVE:-}" = true ]; then
                    export PATH="$mise_bin:$PATH"
                fi
                exec "$@"
                ;;
            *) exit 97;;
            esac
        ''')
        self.stub("fzf", "exit 0")
        self.stub("node", "exit 0")
        self.stub("npm", "exit 0")
        self.prepare_rex()
        workbench = self.root / "nvim"
        workbench.mkdir()
        (workbench / "Makefile").write_text("install update:\n\t@touch completed-$@\n")
        self.env["ILYASYOY_NVIM_WORKBENCH_DIR"] = str(workbench)
        return checkout

    def prepare_rex(self):
        self.env["REX_FIXTURE"] = "closed"
        (self.root / "rex-preferences").write_bytes(plistlib.dumps({}))
        self.stub("defaults", '''
            test "$#" -eq 3
            test "$1" = export && test "$2" = com.superlogical.rex && test "$3" = -
            cat "$TEST_ROOT/rex-preferences"
        ''')
        self.stub("rex", '''
            test "$1" = --autostart=false && test "$2" = --server
            test "$3" = "unix://$HOME/Library/Application Support/rex/server.sock"
            shift 3
            if [ "$*" = "client ls --json" ]; then
                printf '%s\\n' '{"clients":['
                if [ "$REX_FIXTURE" != closed ]; then
                    printf '%s\\n' '{"client_id":"local","connection_state":"connected","info":{"kind":"app","platform":"macos"},"principal":{"transport":"unix"}},'
                fi
                printf '%s\\n' '{"client_id":"remote","connection_state":"connected","info":{"kind":"app","platform":"macos"},"principal":{"transport":"ssh"}}]}'
                exit 0
            fi
            test "$#" -eq 5
            test "$1" = -C && test "$2" = local && test "$3" = do && test "$4" = client.theme.import
            theme=${5#path=}
            test "${theme##*/}" != "$theme" && test -f "$theme"
            printf '%s\\n' "$theme" >> "$TEST_ROOT/rex-imports"
            if [ "$REX_FIXTURE" = disabled ]; then
                printf 'Remote Control is disabled\\n' >&2
                exit 1
            fi
            if [ "$REX_FIXTURE" = partial ] && [[ "$theme" == *Dark.ghostty ]]; then
                printf 'Dark theme import failed\\n' >&2
                exit 1
            fi
            python3 - "$TEST_ROOT/rex-preferences" "${theme##*/}" <<'PYTHON'
import json
from pathlib import Path
import plistlib
import sys

path = Path(sys.argv[1])
preferences = plistlib.loads(path.read_bytes())
themes = json.loads(preferences.get("Workspace.customThemes", b"[]"))
themes.append({"source": {"ghosttyFile": {"fileName": sys.argv[2]}}})
preferences["Workspace.customThemes"] = json.dumps(themes).encode()
path.write_bytes(plistlib.dumps(preferences))
PYTHON
        ''')

    def make(self, checkout, target):
        return subprocess.run(
            ["make", target], cwd=checkout, env=self.env, input="n\n",
            capture_output=True, text=True, timeout=30,
        )

    def test_make_install_and_update_reject_non_macos_without_changes(self):
        self.stub("uname", "printf 'Linux\\n'")
        # Make reads tracked Lua paths even for setup targets; allow only that read.
        self.stub("git", '''
            if [ "$1" = ls-files ]; then exit 0; fi
            printf 'unexpected command: git %s\\n' "$*" >&2
            exit 97
        ''')
        for target in ("install", "update"):
            with self.subTest(target=target):
                result = self.make(ROOT, target)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Workstation setup supports macOS only", result.stdout)
                self.assertNotIn("unexpected command", result.stdout + result.stderr)
                self.assertEqual(list(self.home.iterdir()), [])
                self.assertEqual(list(self.tmp.iterdir()), [])

    def test_make_install_is_repeatable_and_preserves_shell_startup(self):
        checkout = self.prepare_flow()
        rc_target = self.home / "user.zshrc"
        rc_target.write_text(
            "export USER_CONFIG=preserved\n"
            + "".join(f"## start ilyasyoy {name} config ##\n: old {name}\n"
                      f"## end ilyasyoy {name} config ##\n"
                      for name in ("sdkman", "gvm", "fnm"))
        )
        (self.home / ".zshrc").symlink_to(rc_target)
        (self.home / ".zprofile").write_text("export PROFILE_CONFIG=preserved\n")
        for _ in range(2):
            result = self.make(checkout, "install")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            rex_config = self.home / ".config/rex/init.lua"
            self.assertEqual(rex_config.readlink(), checkout / "config/rex/init.lua")
            self.assertTrue(rex_config.is_file())
        self.assertFalse((self.home / "Projects/kb-store").exists())
        rc = (self.home / ".zshrc").read_text()
        self.assertEqual(rc.count("/sh/helpers.sh"), 1)
        self.assertTrue((self.home / ".zshrc").is_symlink())
        self.assertEqual(rc.count("## start ilyasyoy mise config"), 1)
        self.assertNotIn(": old ", rc)
        self.assertEqual((self.home / ".zprofile").read_text().count("## start ilyasyoy mise shims"), 1)
        self.assertTrue((self.home / "Projects/IlyasYOY/0_projects/t-invest-mcp/.git").is_dir())
        self.assertTrue((self.home / "built-t-invest").exists())
        self.assertTrue((self.root / "nvim/completed-install").exists())
        self.assertFalse((self.home / "Projects/IlyasYOY/agent-workbench").exists())
        self.assertFalse((self.home / ".tmux.conf").is_symlink())
        self.assertFalse((self.home / ".amethyst.yml").is_symlink())
        self.assertNotIn('cask "amethyst"', (checkout / "Brewfile.mac.cask").read_text())
        self.assertFalse((self.home / ".config/wezterm").is_symlink())
        self.assertNotIn("unexpected command", result.stderr)
        startup = subprocess.run(
            ["zsh", "-d", "-l", "-i", "-c",
             'test "$USER_CONFIG:$PROFILE_CONFIG:$MISE_STARTED:$MISE_SHIMS_STARTED:$WORKTRUNK_STARTED" '
             '= preserved:preserved:yes:yes:yes'],
            cwd=self.home, env=self.env, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(startup.returncode, 0, startup.stdout + startup.stderr)
        self.assertEqual((self.root / "worktrunk-inits").read_text(), "init\ninit\n")

    def test_worktrunk_cache_preserves_stock_initializer_position_and_falls_back(self):
        def stub_worktrunk(name):
            return self.stub(name, '''
                test "$*" = 'config shell init zsh'
                printf '%s\\n' 'FIXTURE_VERSION' >> "$TEST_ROOT/worktrunk-inits"
                cat <<'ZSH'
wt() { cd -- "$1"; }
compdef _fixture_wt wt
ZSH
            '''.replace("FIXTURE_VERSION", name))

        first = stub_worktrunk("wt-first")
        second = stub_worktrunk("wt-second")
        command = self.bin / "wt"
        command.unlink()
        command.symlink_to(first)
        profiles = self.home / "custom profiles"
        profiles.mkdir()
        self.env["ZDOTDIR"] = str(profiles)
        profile = self.home / "user.zshrc"
        profile.write_text(
            'compdef() { export WT_COMPLETION="$1:$2"; }\n'
            'if command -v wt >/dev/null 2>&1; then eval "$(command wt config shell init zsh)"; fi\n'
            'export WT_READY=${+functions[wt]}\n'
        )
        profile.chmod(0o640)
        (profiles / ".zshrc").symlink_to(profile)
        self.env["XDG_CACHE_HOME"] = str(self.home / "custom cache")
        cache = Path(self.env["XDG_CACHE_HOME"]) / "dotfiles/worktrunk.zsh"
        inits = self.root / "worktrunk-inits"

        def startup(**overrides):
            result = subprocess.run(
                ["zsh", "-d", "-i", "-c",
                 'test "$WT_READY:$WT_COMPLETION" = 1:_fixture_wt:wt && '
                 'wt "$TEST_ROOT" && test "$PWD" = "$TEST_ROOT"'],
                cwd=self.home, env=self.env | overrides, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

        result = self.shell("setup_worktrunk")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((profiles / ".zshrc").readlink(), profile)
        self.assertEqual(profile.stat().st_mode & 0o777, 0o640)
        self.assertEqual(cache.stat().st_mode & 0o777, 0o600)
        startup()
        self.assertEqual(inits.read_text().splitlines(), ["wt-first"])

        startup(WORKTRUNK_BIN=str(first))
        future = cache.stat().st_mtime_ns + 1_000_000_000
        os.utime(first, ns=(future, future))
        startup()
        # Replacing the real executable can preserve an older packaged mtime.
        replacement = stub_worktrunk("wt-replacement")
        past = cache.stat().st_mtime_ns - 1_000_000_000
        os.utime(replacement, ns=(past, past))
        replacement.replace(first)
        startup()
        command.unlink()
        command.symlink_to(second)
        startup()
        cache.unlink()
        startup()
        self.assertEqual(inits.read_text().splitlines(),
                         ["wt-first"] * 3 + ["wt-replacement"] + ["wt-second"] * 2)

    def test_worktrunk_migrates_legacy_cache_and_profile_once(self):
        executable = self.stub("wt", 'printf "wt() { :; }\\n"')
        profile = self.home / ".zshrc"
        profile.write_text(
            "# before\n## start ilyasyoy worktrunk config ##\n"
            'eval "$(command wt config shell init zsh)"\n'
            "## end ilyasyoy worktrunk config ##\n# after\n"
        )
        cache = self.home / ".cache/dotfiles/worktrunk.zsh"
        cache.parent.mkdir(parents=True)
        header = f"# {executable}\n"
        cache.write_text(header + "# custom\n")
        original = profile.read_bytes()
        result = self.shell("setup_worktrunk")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(cache.read_text(), header + "# custom\n")
        self.assertEqual(profile.read_bytes(), original)

        cache.write_text(header + "wt() { :; }\n")
        for _ in range(2):
            result = self.shell("setup_worktrunk")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(cache.read_text().startswith("# Managed by dotfiles for Worktrunk: "))
            self.assertTrue(profile.read_text().startswith("# before\n## start ilyasyoy worktrunk ##\n"))
            self.assertTrue(profile.read_text().endswith("## end ilyasyoy worktrunk ##\n# after\n"))
            self.assertEqual(profile.read_text().count("config shell init zsh"), 1)

    def test_worktrunk_preserves_custom_integration_on_setup_failure(self):
        profile = self.home / ".zshrc"
        custom = 'source <(command wt config shell init zsh) # custom setup\n'
        profile.write_text(custom)
        self.stub("wt", 'printf ":\\n"')
        result = self.shell("setup_worktrunk")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(profile.read_text(), custom)
        cache = self.home / ".cache/dotfiles/worktrunk.zsh"
        original = cache.read_bytes()

        self.stub("wt", 'printf "if true; then\\n"')
        result = self.shell("setup_worktrunk")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(cache.read_bytes(), original)
        self.assertEqual(profile.read_text(), custom)

        self.stub("wt", 'printf ":\\n"; printf "# replaced\\n" >> "$0"')
        result = self.shell("setup_worktrunk")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Worktrunk executable changed", result.stderr)
        self.assertEqual(cache.read_bytes(), original)

        cache.unlink()
        os.mkfifo(cache)
        result = self.shell("setup_worktrunk")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Expected a managed file", result.stderr)

    def test_worktrunk_uses_absolute_default_for_relative_xdg_cache(self):
        self.env["XDG_CACHE_HOME"] = "relative-cache"
        self.stub("wt", '''
            test "$*" = 'config shell init zsh'
            printf 'init\\n' >> "$TEST_ROOT/worktrunk-inits"
            printf 'wt() { :; }\\n'
        ''')
        result = self.shell("setup_worktrunk")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((self.home / ".cache/dotfiles/worktrunk.zsh").is_file())
        self.assertFalse((self.home / "relative-cache").exists())
        result = subprocess.run(
            ["/bin/zsh", "-d", "-i", "-c", '(( $+functions[wt] ))'],
            cwd=self.root, env=self.env, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.root / "worktrunk-inits").read_text(), "init\n")

    def test_mise_login_shims_fast_path_preserves_path_order_and_custom_layouts(self):
        self.stub("mise", 'test "$*" = "activate zsh --shims"; printf "MISE_FALLBACK=ran\\n"')
        result = self.shell(f'source "{ROOT}/sh/setup/mise.sh"; setup_mise_profiles')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        shims = self.home / ".local/share/mise/shims"
        shims.mkdir(parents=True)
        managed = self.home / ".config/mise/conf.d/ilyasyoy.toml"
        managed.parent.mkdir(parents=True)
        managed.write_text('[tools]\nnode = "lts"\n')
        inherited = self.env["PATH"]

        def startup(path, overrides, expected_path, fallback):
            result = subprocess.run(
                ["/bin/zsh", "-d", "-l", "-c", 'printf "%s\\n%s\\n" "$PATH" "$MISE_FALLBACK"'],
                cwd=self.home, env=self.env | overrides | {"PATH": path},
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(), [expected_path, fallback])

        for path, overrides, expected_path, fallback in (
            (inherited, {}, f"{shims}:{inherited}", ""),
            (f"{inherited}:{shims}", {}, f"{shims}:{inherited}:{shims}", ""),
            (f"{shims}:{inherited}", {}, f"{shims}:{inherited}", ""),
            (f"{self.bin}-other:/usr/bin:/bin", {}, f"{self.bin}-other:/usr/bin:/bin", "ran"),
            (inherited, {"MISE_DATA_DIR": "/other"}, inherited, "ran"),
            (inherited, {"MISE_SHIMS_DIR": "/other"}, inherited, "ran"),
            (inherited, {"MISE_SHIMS_DIR": ""}, inherited, "ran"),
            (inherited, {"XDG_DATA_HOME": "/other"}, inherited, "ran"),
            (inherited, {"MISE_GLOBAL_CONFIG_FILE": "/other"}, inherited, "ran"),
        ):
            with self.subTest(path=path, overrides=overrides):
                startup(path, overrides, expected_path, fallback)

        custom = managed.parent.parent / "config.toml"
        custom.write_text('[settings]\nshims_dir = "/custom-shims"\n')
        startup(inherited, {}, inherited, "ran")
        custom.unlink()
        managed.write_text('[settings]\n"shims_\\u0064ir" = "/custom-shims"\n')
        startup(inherited, {}, inherited, "ran")

    def test_failed_mise_install_preserves_legacy_profile(self):
        checkout = self.prepare_flow()
        legacy = "## start ilyasyoy sdkman config ##\n: old\n## end ilyasyoy sdkman config ##\n"
        (self.home / ".zshrc").write_text(legacy)
        self.env["FAIL_OPERATION"] = "mise-install"
        result = self.make(checkout, "install")
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(legacy, (self.home / ".zshrc").read_text())
        self.assertFalse((self.home / ".config/mise/conf.d/ilyasyoy.toml").exists())
        self.assertFalse((self.home / "built-go").exists())

    def test_make_install_preserves_existing_notes_and_links(self):
        checkout = self.prepare_flow()
        kb = self.home / "Projects/kb-store"
        kb.mkdir(parents=True)
        note = kb / "README.md"
        note.write_text("user notes\n")
        link = self.home / ".kb-store"
        link.symlink_to(kb)
        for _ in range(2):
            result = self.make(checkout, "install")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(note.read_text(), "user notes\n")
            self.assertEqual(link.readlink(), kb)
            self.assertFalse((kb / ".git").exists())

    def test_make_install_imports_rex_themes_once(self):
        checkout = self.prepare_flow()
        self.env["REX_FIXTURE"] = "ready"
        expected = [
            str(checkout / "config/rex/themes" / f"IlyasYOY Monochrome {mode}.ghostty")
            for mode in ("Light", "Dark")
        ]
        imports = self.root / "rex-imports"
        result = self.make(checkout, "install")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(imports.read_text().splitlines(), expected)

        self.env["REX_FIXTURE"] = "closed"
        result = self.make(checkout, "install")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(imports.read_text().splitlines(), expected)
        self.assertNotIn("For automatic theme import", result.stdout)

    def test_make_install_continues_when_rex_is_closed_or_remote_control_is_disabled(self):
        checkout = self.prepare_flow()
        imports = self.root / "rex-imports"
        for mode, reason in (
            ("closed", "Expected one connected local Rex app."),
            ("disabled", "Remote Control is disabled"),
        ):
            with self.subTest(mode=mode):
                self.env["REX_FIXTURE"] = mode
                result = self.make(checkout, "install")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn(reason, result.stdout)
                self.assertIn("Settings > General", result.stdout)
                self.assertIn("Settings > Themes > Import Theme", result.stdout)
                self.assertEqual(imports.exists(), mode == "disabled")

    def test_make_install_retries_only_missing_rex_theme_after_partial_failure(self):
        checkout = self.prepare_flow()
        self.env["REX_FIXTURE"] = "partial"
        result = self.make(checkout, "install")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Dark theme import failed", result.stdout)

        self.env["REX_FIXTURE"] = "ready"
        result = self.make(checkout, "install")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        imports = (self.root / "rex-imports").read_text().splitlines()
        self.assertEqual(
            [Path(path).name for path in imports],
            [f"IlyasYOY Monochrome {mode}.ghostty" for mode in ("Light", "Dark", "Dark")],
        )
        self.assertNotIn("For automatic theme import", result.stdout)

    def test_make_update_installs_new_manifest_dependency_and_links_rex(self):
        checkout = self.prepare_flow()
        self.env["REX_FIXTURE"] = "ready"
        config_home = self.home / "custom config"
        self.env["XDG_CONFIG_HOME"] = str(config_home)
        required = self.home / "Projects/IlyasYOY/0_projects/t-invest-mcp"
        (required / ".git").mkdir(parents=True)
        (required / "Makefile").write_text(
            "install:\n\tgo install ./cmd/t-invest-mcp\n\t@touch built\n"
        )
        (self.home / ".password-store/.git").mkdir(parents=True)
        result = self.make(checkout, "update")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        packages = (self.root / "installed-packages").read_text()
        self.assertIn('brew "new-dependency"', packages)
        self.assertIn('cask "rex-app"', packages)
        self.assertNotIn('brew "tmux"', packages)
        self.assertNotIn('cask "wezterm"', packages)
        self.assertEqual(
            (config_home / "rex/init.lua").readlink(), checkout / "config/rex/init.lua"
        )
        self.assertFalse((self.root / "rex-imports").exists())
        self.assertTrue((required / "built").exists())
        self.assertTrue((self.root / "nvim/completed-update").exists())
        self.assertFalse((self.home / "Projects/IlyasYOY/agent-workbench").exists())

    def test_rex_config_preserves_existing_file_and_symlink(self):
        config = self.home / ".config/rex/init.lua"
        config.parent.mkdir(parents=True)
        config.write_text("-- user settings\n")

        setup = f'source "{ROOT}/sh/setup/mac.sh"; setup_rex_config'
        result = self.shell(setup)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("exists but is not a symlink", result.stdout)
        self.assertEqual(config.read_text(), "-- user settings\n")

        config.unlink()
        target = self.home / "user-rex.lua"
        config.symlink_to(target)
        result = self.shell(setup)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("is a symlink to another target", result.stdout)
        self.assertEqual(config.readlink(), target)
        self.assertFalse(target.exists())

    def test_make_install_stops_after_required_failures(self):
        checkout = self.prepare_flow()
        for operation in ("download", "bundle", "clone"):
            with self.subTest(operation=operation):
                self.env["FAIL_OPERATION"] = operation
                result = self.make(checkout, "install")
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertNotIn("Setup completed successfully", result.stdout)
                self.assertFalse((self.home / "built-t-invest").exists())
                self.assertFalse((self.root / "nvim/completed-install").exists())

    def test_make_update_stops_after_required_failures(self):
        checkout = self.prepare_flow()
        (self.home / "Projects/IlyasYOY/0_projects/t-invest-mcp/.git").mkdir(parents=True)
        for operation in ("pull", "update", "bundle", "upgrade", "personal-pull"):
            with self.subTest(operation=operation):
                self.env["FAIL_OPERATION"] = operation
                result = self.make(checkout, "update")
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertFalse((self.home / "built-go").exists())
                self.assertFalse((self.root / "nvim/completed-update").exists())

    def test_missing_required_build_checkout_stops_update(self):
        checkout = self.prepare_flow()
        result = self.make(checkout, "update")
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Required build checkout is missing", result.stdout)
        self.assertFalse((self.home / "built-go").exists())

if __name__ == "__main__":
    unittest.main()
