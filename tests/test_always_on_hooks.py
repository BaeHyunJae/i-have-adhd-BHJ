import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class AlwaysOnHookTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.plugin_root = Path(self.temp_dir.name) / "plugin with spaces"
        shutil.copytree(ROOT / "hooks", self.plugin_root / "hooks")
        shutil.copytree(ROOT / "skills", self.plugin_root / "skills")
        self.config_dir = Path(self.temp_dir.name) / "claude config"
        self.config_dir.mkdir()

    def runtimes(self):
        runtimes = []
        if node := shutil.which("node"):
            runtimes.append(("node", [node, self.plugin_root / "hooks" / "always-on.mjs"]))
        if sh := shutil.which("sh"):
            runtimes.append(("sh", [sh, self.plugin_root / "hooks" / "always-on.sh"]))
        if powershell := shutil.which("pwsh") or shutil.which("powershell"):
            runtimes.append(
                (
                    "powershell",
                    [
                        powershell,
                        "-NoProfile",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-File",
                        self.plugin_root / "hooks" / "always-on.ps1",
                    ],
                )
            )
        return runtimes

    def run_hook(self, command, payload=None):
        env = os.environ.copy()
        env["CLAUDE_CONFIG_DIR"] = str(self.config_dir)
        # Always hand the hook a closed stdin. Claude Code writes a payload and
        # closes the pipe; a test that let the runner's own stdin through would
        # leave the hooks that read it waiting on a pipe nobody closes.
        return subprocess.run(
            [str(part) for part in command],
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            input="" if payload is None else json.dumps(payload),
        )

    def run_codex_hook(self, plugin_root=None, *, set_env=True, substitute_command=False):
        config = json.loads((ROOT / "hooks" / "hooks.json").read_text())
        hook = config["hooks"]["SessionStart"][0]["hooks"][0]
        env = os.environ.copy()
        env["CLAUDE_CONFIG_DIR"] = str(self.config_dir)
        plugin_root = plugin_root or self.plugin_root
        command = hook["command"]
        if set_env:
            env["CLAUDE_PLUGIN_ROOT"] = str(plugin_root)
            env["PLUGIN_ROOT"] = str(plugin_root)
        else:
            env.pop("CLAUDE_PLUGIN_ROOT", None)
            env.pop("PLUGIN_ROOT", None)
        if substitute_command:
            command = command.replace("${CLAUDE_PLUGIN_ROOT}", str(plugin_root))
        return subprocess.run(
            command,
            check=False,
            capture_output=True,
            env=env,
            input=json.dumps(
                {
                    "session_id": "test-session",
                    "cwd": str(self.plugin_root),
                    "hook_event_name": "SessionStart",
                    "source": "startup",
                }
            ),
            shell=True,
            text=True,
        )

    def run_prompt(self, session_id):
        node = shutil.which("node")
        if not node:
            self.skipTest("the UserPromptSubmit hook needs node")
        return self.run_hook(
            [node, self.plugin_root / "hooks" / "session-state.mjs"],
            {"session_id": session_id, "prompt": "hello"},
        )

    @staticmethod
    def normalize(stdout):
        # The banner embeds the flag path. On Windows the sh runtime joins it
        # with "/" while node and PowerShell join with "\"; both name the same
        # file, so unify separators (and newlines) before comparing runtimes.
        return stdout.replace("\r\n", "\n").replace("\\", "/")

    def test_hook_is_silent_without_opt_in_flag(self):
        self.assertTrue(self.runtimes(), "no hook runtime is available")

        for name, command in self.runtimes():
            with self.subTest(runtime=name):
                result = self.run_hook(command)
                self.assertEqual(0, result.returncode)
                self.assertEqual("", result.stdout)
                self.assertEqual("", result.stderr)

    def test_runtimes_strip_frontmatter_with_trailing_whitespace(self):
        skill_path = self.plugin_root / "skills" / "i-have-adhd" / "SKILL.md"
        skill_path.write_text("---   \nname: fixture\n--- \t\nFixture body.\n")
        (self.config_dir / ".i-have-adhd-always").touch()
        outputs = {}

        for name, command in self.runtimes():
            with self.subTest(runtime=name):
                result = self.run_hook(command)
                self.assertEqual(0, result.returncode)
                self.assertEqual("", result.stderr)
                normalized = self.normalize(result.stdout)
                self.assertNotIn("name: fixture", normalized)
                self.assertIn("\n\nFixture body.\n", normalized)
                outputs[name] = normalized

        self.assertEqual(1, len(set(outputs.values())))

    def test_runtimes_keep_content_when_frontmatter_is_unclosed(self):
        # An opening --- with no closing delimiter is not frontmatter. Keeping
        # the whole file beats injecting a banner that promises "the ruleset
        # below" followed by nothing.
        skill_path = self.plugin_root / "skills" / "i-have-adhd" / "SKILL.md"
        skill_path.write_text("---\nname: fixture\nFixture body, fence never closed.\n")
        (self.config_dir / ".i-have-adhd-always").touch()
        outputs = {}

        for name, command in self.runtimes():
            with self.subTest(runtime=name):
                result = self.run_hook(command)
                self.assertEqual(0, result.returncode)
                self.assertEqual("", result.stderr)
                normalized = self.normalize(result.stdout)
                self.assertIn("Fixture body, fence never closed.", normalized)
                outputs[name] = normalized

        self.assertEqual(1, len(set(outputs.values())))

    def test_runtimes_strip_an_empty_frontmatter_block(self):
        # An opening --- immediately followed by the closing --- is a valid but
        # empty frontmatter block. The Node regex required a newline before the
        # closing delimiter, so it left the block in place while the sh and
        # PowerShell hooks stripped it — a parity gap the other cases missed.
        skill_path = self.plugin_root / "skills" / "i-have-adhd" / "SKILL.md"
        skill_path.write_text("---\n---\nFixture body.\n")
        (self.config_dir / ".i-have-adhd-always").touch()
        outputs = {}

        for name, command in self.runtimes():
            with self.subTest(runtime=name):
                result = self.run_hook(command)
                self.assertEqual(0, result.returncode)
                self.assertEqual("", result.stderr)
                normalized = self.normalize(result.stdout)
                self.assertNotIn("\n---\n", normalized)
                self.assertIn("\n\nFixture body.\n", normalized)
                outputs[name] = normalized

        self.assertEqual(1, len(set(outputs.values())))

    def test_runtimes_use_the_first_closing_frontmatter_delimiter(self):
        skill_path = self.plugin_root / "skills" / "i-have-adhd" / "SKILL.md"
        (self.config_dir / ".i-have-adhd-always").touch()
        cases = (
            ("---\n---\nBODY\n---\nTAIL\n", "BODY\n---\nTAIL\n"),
            ("---\nname: fixture\n---\nBODY\n---\nTAIL\n", "BODY\n---\nTAIL\n"),
            ("---\nname: fixture\nBODY\n", "---\nname: fixture\nBODY\n"),
        )
        for source, expected in cases:
            skill_path.write_text(source)
            for name, command in self.runtimes():
                with self.subTest(runtime=name, source=source):
                    result = self.run_hook(command)
                    self.assertEqual(0, result.returncode, result.stderr)
                    self.assertEqual("", result.stderr)
                    self.assertEqual(expected, self.normalize(result.stdout).split("\n\n", 1)[1])

    def test_codex_command_runs_the_hook_instead_of_parsing_session_json(self):
        (self.config_dir / ".i-have-adhd-always").touch()

        result = self.run_codex_hook()

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", result.stderr)
        self.assertIn("ADHD MODE ACTIVE (always-on)", result.stdout)

    def test_codex_command_is_silent_without_opt_in_flag(self):
        result = self.run_codex_hook()

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", result.stderr)
        self.assertEqual("", result.stdout)

    def test_codex_command_swallows_missing_plugin_errors(self):
        result = self.run_codex_hook(self.plugin_root / "missing plugin")

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", result.stderr)
        self.assertEqual("", result.stdout)

    def test_command_falls_back_to_substituted_plugin_root_when_env_is_unset(self):
        (self.config_dir / ".i-have-adhd-always").touch()

        result = self.run_codex_hook(set_env=False, substitute_command=True)

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", result.stderr)
        self.assertIn("ADHD MODE ACTIVE (always-on)", result.stdout)

    def test_command_is_silent_when_plugin_root_is_unset_and_unsubstituted(self):
        (self.config_dir / ".i-have-adhd-always").touch()

        result = self.run_codex_hook(set_env=False, substitute_command=False)

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", result.stderr)
        self.assertEqual("", result.stdout)

    def test_hook_uses_a_shared_claude_and_codex_launcher(self):
        config = json.loads((ROOT / "hooks" / "hooks.json").read_text())
        hook = config["hooks"]["SessionStart"][0]["hooks"][0]

        self.assertNotIn("args", hook)
        command = hook["command"]
        self.assertRegex(command, r'^node(?: --input-type=module)? -e "')
        self.assertIn("process.env.CLAUDE_PLUGIN_ROOT", command)
        self.assertIn("process.env.PLUGIN_ROOT", command)
        self.assertIn("process.argv[1]", command)
        self.assertIn("await import", command)
        self.assertIn(".catch", command)
        self.assertTrue(command.endswith('"${CLAUDE_PLUGIN_ROOT}"'))

    def test_runtimes_stay_silent_for_a_session_turned_off(self):
        # SessionStart fires again on resume and compaction, so a mid-session
        # "stop adhd mode" is only worth anything if the re-injection honours it.
        (self.config_dir / ".i-have-adhd-always").touch()
        (self.config_dir / ".i-have-adhd-off-session-one").touch()

        for name, command in self.runtimes():
            with self.subTest(runtime=name):
                result = self.run_hook(
                    command, {"session_id": "session-one", "source": "compact"}
                )
                self.assertEqual(0, result.returncode)
                self.assertEqual("", result.stdout)
                self.assertEqual("", result.stderr)

    def test_runtimes_inject_for_a_session_that_was_not_turned_off(self):
        # The marker is named after one session so it cannot silence another
        # running beside it.
        (self.config_dir / ".i-have-adhd-always").touch()
        (self.config_dir / ".i-have-adhd-off-session-one").touch()

        for name, command in self.runtimes():
            with self.subTest(runtime=name):
                result = self.run_hook(
                    command, {"session_id": "session-two", "source": "compact"}
                )
                self.assertEqual(0, result.returncode)
                self.assertIn("ADHD MODE ACTIVE", self.normalize(result.stdout))
                self.assertEqual("", result.stderr)

    def test_runtimes_inject_when_the_payload_names_no_session(self):
        # A payload the hook cannot read leaves it no session to check, and
        # staying silent then would suppress the ruleset for a user who never
        # asked for that. Injecting is the behaviour this check was added to.
        (self.config_dir / ".i-have-adhd-always").touch()
        (self.config_dir / ".i-have-adhd-off-session-one").touch()

        for name, command in self.runtimes():
            with self.subTest(runtime=name):
                result = self.run_hook(command)
                self.assertEqual(0, result.returncode)
                self.assertIn("ADHD MODE ACTIVE", self.normalize(result.stdout))
                self.assertEqual("", result.stderr)

    def test_flag_enabled_midchat_waits_for_real_session_start_in_each_runtime(self):
        flag = self.config_dir / ".i-have-adhd-always"
        for name, command in self.runtimes():
            with self.subTest(runtime=name):
                flag.unlink(missing_ok=True)
                session_id = "flag-toggle-" + name
                loaded = self.config_dir / (".i-have-adhd-loaded-" + session_id)
                startup = self.run_hook(command, {"session_id": session_id, "source": "startup"})
                self.assertEqual(0, startup.returncode, startup.stderr)
                self.assertEqual("", startup.stdout)
                self.assertFalse(loaded.exists())

                flag.touch()
                prompt = self.run_prompt(session_id)
                self.assertEqual(0, prompt.returncode, prompt.stderr)
                self.assertEqual("", prompt.stdout)

                resumed = self.run_hook(command, {"session_id": session_id, "source": "resume"})
                self.assertEqual(0, resumed.returncode, resumed.stderr)
                self.assertIn("ADHD MODE ACTIVE", resumed.stdout)
                self.assertEqual(b"", loaded.read_bytes())
                reminder = self.run_prompt(session_id)
                self.assertEqual(0, reminder.returncode, reminder.stderr)
                self.assertIn("always-on preference is ON", reminder.stdout)

    def test_suppressed_session_start_clears_loaded_signal_in_each_runtime(self):
        flag = self.config_dir / ".i-have-adhd-always"
        for name, command in self.runtimes():
            for suppression in ("flag-off", "session-off"):
                with self.subTest(runtime=name, suppression=suppression):
                    flag.touch()
                    session_id = name + "-" + suppression
                    loaded = self.config_dir / (".i-have-adhd-loaded-" + session_id)
                    off = self.config_dir / (".i-have-adhd-off-" + session_id)
                    initial = self.run_hook(command, {"session_id": session_id, "source": "startup"})
                    self.assertEqual(0, initial.returncode, initial.stderr)
                    self.assertIn("ADHD MODE ACTIVE", initial.stdout)
                    self.assertEqual(b"", loaded.read_bytes())
                    if suppression == "flag-off":
                        flag.unlink()
                    else:
                        off.touch()

                    suppressed = self.run_hook(command, {"session_id": session_id, "source": "compact"})
                    self.assertEqual(0, suppressed.returncode, suppressed.stderr)
                    self.assertEqual("", suppressed.stdout)
                    self.assertFalse(loaded.exists())
                    flag.touch()
                    off.unlink(missing_ok=True)
                    self.assertEqual("", self.run_prompt(session_id).stdout)

    def test_runtimes_do_not_publish_loaded_signal_for_invalid_session_ids(self):
        (self.config_dir / ".i-have-adhd-always").touch()
        for name, command in self.runtimes():
            for session_id in ("../escaped", "bad/id", "x" * 129, 123):
                with self.subTest(runtime=name, session_id=session_id):
                    result = self.run_hook(command, {"session_id": session_id})
                    self.assertEqual(0, result.returncode, result.stderr)
                    self.assertIn("ADHD MODE ACTIVE", result.stdout)
                    self.assertEqual([], list(self.config_dir.glob(".i-have-adhd-loaded-*")))

    def test_runtimes_emit_complete_body_when_loaded_signal_cannot_be_invalidated(self):
        (self.config_dir / ".i-have-adhd-always").touch()
        body = "Complete ruleset head.\n---\nComplete ruleset tail.\n"
        skill_path = self.plugin_root / "skills" / "i-have-adhd" / "SKILL.md"
        skill_path.write_text("---\nname: fixture\n---\n" + body)
        self.assertTrue(self.runtimes(), "no hook runtime is available")
        for name, command in self.runtimes():
            with self.subTest(runtime=name):
                session_id = "clear-failed-" + name
                loaded = self.config_dir / (".i-have-adhd-loaded-" + session_id)
                # A nonempty directory at the signal path fails file unlink in
                # every runtime without relying on platform permission emulation.
                loaded.mkdir()
                retained = loaded / "retained"
                retained.write_text("old signal obstruction")
                result = self.run_hook(command, {"session_id": session_id, "source": "compact"})
                self.assertEqual(0, result.returncode, result.stderr)
                self.assertEqual("", result.stderr)
                self.assertIn("ADHD MODE ACTIVE (always-on)", result.stdout)
                self.assertEqual(body, self.normalize(result.stdout).split("\n\n", 1)[1])
                self.assertEqual("old signal obstruction", retained.read_text())
                self.assertTrue(loaded.is_dir())

    def _install_cached_plugin(self, config_dir):
        cached_root = config_dir / "plugins" / "cache" / "i-have-adhd" / "i-have-adhd" / "0.5.0"
        shutil.copytree(ROOT / "hooks", cached_root / "hooks")
        shutil.copytree(ROOT / "skills", cached_root / "skills")
        return cached_root

    def _runtimes_for(self, plugin_root):
        runtimes = []
        if node := shutil.which("node"):
            runtimes.append(("node", [node, plugin_root / "hooks" / "always-on.mjs"]))
        if sh := shutil.which("sh"):
            runtimes.append(("sh", [sh, plugin_root / "hooks" / "always-on.sh"]))
        if powershell := shutil.which("pwsh") or shutil.which("powershell"):
            runtimes.append(
                (
                    "powershell",
                    [
                        powershell,
                        "-NoProfile",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-File",
                        plugin_root / "hooks" / "always-on.ps1",
                    ],
                )
            )
        return runtimes

    def test_runtimes_resolve_config_dir_from_plugin_cache_when_env_scrubbed(self):
        custom_config = Path(self.temp_dir.name) / "custom claude"
        cached_root = self._install_cached_plugin(custom_config)
        flag_path = custom_config / ".i-have-adhd-always"
        flag_path.touch()
        fake_home = Path(self.temp_dir.name) / "empty home"
        fake_home.mkdir()

        env = os.environ.copy()
        env.pop("CLAUDE_CONFIG_DIR", None)
        env.pop("PLUGIN_ROOT", None)
        env.pop("CLAUDE_PLUGIN_ROOT", None)
        env.pop("I_HAVE_ADHD_CLIENT", None)
        env["HOME"] = str(fake_home)
        env["USERPROFILE"] = str(fake_home)

        outputs = {}
        for name, command in self._runtimes_for(cached_root):
            with self.subTest(runtime=name):
                result = subprocess.run(
                    [str(part) for part in command],
                    check=False,
                    capture_output=True,
                    text=True,
                    env=env,
                )
                self.assertEqual(0, result.returncode, result.stderr)
                self.assertEqual("", result.stderr)
                normalized = self.normalize(result.stdout)
                self.assertIn("ADHD MODE ACTIVE (always-on)", normalized)
                self.assertIn("custom claude/.i-have-adhd-always", normalized)
                outputs[name] = normalized

        self.assertTrue(outputs)

    def test_runtimes_fall_back_to_home_claude_when_cache_parent_has_no_flag(self):
        codex_home = Path(self.temp_dir.name) / "codex home"
        cached_root = self._install_cached_plugin(codex_home)
        fake_home = Path(self.temp_dir.name) / "fake home"
        (fake_home / ".claude").mkdir(parents=True)
        (fake_home / ".claude" / ".i-have-adhd-always").touch()

        env = os.environ.copy()
        env.pop("CLAUDE_CONFIG_DIR", None)
        env.pop("PLUGIN_ROOT", None)
        env.pop("CLAUDE_PLUGIN_ROOT", None)
        env.pop("I_HAVE_ADHD_CLIENT", None)
        env["HOME"] = str(fake_home)
        env["USERPROFILE"] = str(fake_home)

        for name, command in self._runtimes_for(cached_root):
            if name == "powershell":
                # PowerShell resolves UserProfile via the OS profile API rather than $env:USERPROFILE.
                continue
            with self.subTest(runtime=name):
                result = subprocess.run(
                    [str(part) for part in command],
                    check=False,
                    capture_output=True,
                    text=True,
                    env=env,
                )
                self.assertEqual(0, result.returncode, result.stderr)
                self.assertEqual("", result.stderr)
                normalized = self.normalize(result.stdout)
                self.assertIn("ADHD MODE ACTIVE (always-on)", normalized)
                self.assertIn(".claude/.i-have-adhd-always", normalized)

    def test_codex_plugin_root_does_not_read_flag_from_codex_cache_parent(self):
        codex_home = Path(self.temp_dir.name) / "codex home"
        cached_root = self._install_cached_plugin(codex_home)
        (codex_home / ".i-have-adhd-always").touch()
        fake_home = Path(self.temp_dir.name) / "empty home"
        fake_home.mkdir()

        env = os.environ.copy()
        env.pop("CLAUDE_CONFIG_DIR", None)
        env.pop("CLAUDE_PLUGIN_ROOT", None)
        env.pop("I_HAVE_ADHD_CLIENT", None)
        env["PLUGIN_ROOT"] = str(cached_root)
        env["HOME"] = str(fake_home)
        env["USERPROFILE"] = str(fake_home)

        for name, command in self._runtimes_for(cached_root):
            if name == "powershell":
                continue
            with self.subTest(runtime=name):
                result = subprocess.run(
                    [str(part) for part in command],
                    check=False,
                    capture_output=True,
                    text=True,
                    env=env,
                )
                self.assertEqual(0, result.returncode, result.stderr)
                self.assertEqual("", result.stderr)
                self.assertEqual("", result.stdout)

    def test_copilot_ignores_claude_cache_parent_flag(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not available")
        custom_config = Path(self.temp_dir.name) / "custom claude"
        cached_root = self._install_cached_plugin(custom_config)
        (custom_config / ".i-have-adhd-always").touch()
        copilot_home = Path(self.temp_dir.name) / "copilot home"
        copilot_home.mkdir()

        env = os.environ.copy()
        env.pop("CLAUDE_CONFIG_DIR", None)
        env.pop("PLUGIN_ROOT", None)
        env.pop("CLAUDE_PLUGIN_ROOT", None)
        env["I_HAVE_ADHD_CLIENT"] = "copilot"
        env["COPILOT_HOME"] = str(copilot_home)

        result = subprocess.run(
            [node, str(cached_root / "hooks" / "always-on.mjs")],
            check=False,
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", result.stderr)
        self.assertEqual("", result.stdout)

    def test_runtimes_emit_the_body_as_utf8(self):
        # The ruleset is injected verbatim into every response, so a runtime
        # that re-encodes it corrupts the rules themselves. Windows PowerShell
        # writes [Console]::Out through the console code page -- IBM437 on a
        # default en-US install -- which has no mapping for these characters.
        body = "Regla: di la conclusion primero. \u4e2d\u6587\u89c4\u5219\u3002 Caf\u00e9 \u2014 r\u00e8gle."
        skill_path = self.plugin_root / "skills" / "i-have-adhd" / "SKILL.md"
        skill_path.write_text(f"---\nname: fixture\n---\n{body}\n", encoding="utf-8")
        (self.config_dir / ".i-have-adhd-always").touch()
        outputs = {}

        for name, command in self.runtimes():
            with self.subTest(runtime=name):
                result = self.run_hook(command)
                self.assertEqual(0, result.returncode)
                self.assertEqual("", result.stderr)
                normalized = self.normalize(result.stdout)
                self.assertIn(body, normalized)
                outputs[name] = normalized

        self.assertEqual(1, len(set(outputs.values())))

    def _scrubbed_env(self, fake_home):
        env = os.environ.copy()
        env.pop("CLAUDE_CONFIG_DIR", None)
        env.pop("PLUGIN_ROOT", None)
        env.pop("CLAUDE_PLUGIN_ROOT", None)
        env.pop("I_HAVE_ADHD_CLIENT", None)
        env["HOME"] = str(fake_home)
        env["USERPROFILE"] = str(fake_home)
        return env

    def test_session_state_follows_the_flag_when_config_dir_is_scrubbed(self):
        # CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1 hides CLAUDE_CONFIG_DIR from every
        # hook. SessionStart finds the flag beside the plugin cache, so the
        # UserPromptSubmit hook must look there too: otherwise it writes the OFF
        # marker under a ~/.claude that may not exist, and the next compaction
        # re-injects the ruleset the user turned off.
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not available")
        custom_config = Path(self.temp_dir.name) / "custom claude"
        cached_root = self._install_cached_plugin(custom_config)
        (custom_config / ".i-have-adhd-always").touch()
        fake_home = Path(self.temp_dir.name) / "home without claude"
        fake_home.mkdir()
        env = self._scrubbed_env(fake_home)

        def run(script, payload):
            return subprocess.run(
                [node, str(cached_root / "hooks" / script)],
                check=False,
                capture_output=True,
                text=True,
                env=env,
                input=json.dumps(payload),
            )

        started = run("always-on.mjs", {"session_id": "scrubbed", "source": "startup"})
        self.assertIn("ADHD MODE ACTIVE", started.stdout)
        reminder = run("session-state.mjs", {"session_id": "scrubbed", "prompt": "hello"})
        self.assertIn("always-on preference is ON", reminder.stdout)
        stopped = run("session-state.mjs", {"session_id": "scrubbed", "prompt": "stop adhd mode"})
        self.assertEqual(0, stopped.returncode, stopped.stderr)
        self.assertTrue((custom_config / ".i-have-adhd-off-scrubbed").exists())
        self.assertFalse((fake_home / ".claude").exists())
        compacted = run("always-on.mjs", {"session_id": "scrubbed", "source": "compact"})
        self.assertEqual(0, compacted.returncode, compacted.stderr)
        self.assertEqual("", compacted.stdout)

    def test_runtimes_honour_an_off_marker_beside_a_cache_parent_flag(self):
        custom_config = Path(self.temp_dir.name) / "custom claude"
        cached_root = self._install_cached_plugin(custom_config)
        (custom_config / ".i-have-adhd-always").touch()
        (custom_config / ".i-have-adhd-off-scrubbed").touch()
        fake_home = Path(self.temp_dir.name) / "home without claude"
        fake_home.mkdir()
        env = self._scrubbed_env(fake_home)

        runtimes = self._runtimes_for(cached_root)
        self.assertTrue(runtimes, "no hook runtime is available")
        for name, command in runtimes:
            with self.subTest(runtime=name):
                result = subprocess.run(
                    [str(part) for part in command],
                    check=False,
                    capture_output=True,
                    text=True,
                    env=env,
                    input=json.dumps({"session_id": "scrubbed", "source": "compact"}),
                )
                self.assertEqual(0, result.returncode, result.stderr)
                self.assertEqual("", result.stdout)


class SessionStateHookTest(unittest.TestCase):
    """The UserPromptSubmit hook: records the off phrase, restates the ruleset."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.plugin_root = Path(self.temp_dir.name) / "plugin"
        shutil.copytree(ROOT / "hooks", self.plugin_root / "hooks")
        shutil.copytree(ROOT / "skills", self.plugin_root / "skills")
        self.config_dir = Path(self.temp_dir.name) / "claude config"
        self.config_dir.mkdir()
        self.node = shutil.which("node")
        if not self.node:
            self.skipTest("this hook has no shell fallback, so it needs node")

    def run_hook(self, prompt, session_id="session-one"):
        env = os.environ.copy()
        env["CLAUDE_CONFIG_DIR"] = str(self.config_dir)
        return subprocess.run(
            [self.node, str(self.plugin_root / "hooks" / "session-state.mjs")],
            check=False,
            capture_output=True,
            text=True,
            env=env,
            input=json.dumps({"session_id": session_id, "prompt": prompt}),
        )

    def marker(self, session_id="session-one"):
        return self.config_dir / (".i-have-adhd-off-" + session_id)

    def run_session_start(self, session_id="session-one", source="startup"):
        env = os.environ.copy()
        env["CLAUDE_CONFIG_DIR"] = str(self.config_dir)
        return subprocess.run(
            [self.node, str(self.plugin_root / "hooks" / "always-on.mjs")],
            check=False,
            capture_output=True,
            text=True,
            env=env,
            input=json.dumps({"session_id": session_id, "source": source}),
        )

    def test_records_the_off_phrase_against_the_session(self):
        (self.config_dir / ".i-have-adhd-always").touch()

        result = self.run_hook("stop adhd mode")

        self.assertEqual(0, result.returncode)
        self.assertTrue(self.marker().exists())
        self.assertEqual("", result.stdout)

    def test_the_skill_invocation_turns_it_back_on(self):
        # Both shapes the invocation arrives in. The harness wraps a user-invoked
        # skill in a <command-name> envelope and names a plugin-provided one as
        # /<plugin>:<skill>, which is what a real invocation of this skill looks
        # like; the bare form is what a plain typed command looks like.
        for prompt in (
            "<command-name>/i-have-adhd:i-have-adhd</command-name>",
            "/i-have-adhd",
        ):
            with self.subTest(prompt=prompt):
                (self.config_dir / ".i-have-adhd-always").touch()
                self.assertIn("ADHD MODE ACTIVE", self.run_session_start().stdout)
                self.marker().touch()

                result = self.run_hook(prompt)

                self.assertEqual(0, result.returncode)
                self.assertFalse(self.marker().exists())
                self.assertIn("always-on preference is ON", result.stdout)

    def test_quoted_and_fenced_text_is_discussion_not_instruction(self):
        # The phrase appears in this project's own docs, in the ruleset the
        # SessionStart hook injects, and in any conversation about the plugin.
        # Acting on a quotation would turn the mode off for talking about it.
        (self.config_dir / ".i-have-adhd-always").touch()

        for prompt in ('the docs say "stop adhd mode" somewhere', "run `normal mode`", "```\nstop adhd mode\n```"):
            with self.subTest(prompt=prompt):
                result = self.run_hook(prompt)
                self.assertEqual(0, result.returncode)
                self.assertFalse(self.marker().exists())

    def test_actual_smart_double_quoted_install_document_is_discussion(self):
        (self.config_dir / ".i-have-adhd-always").touch()
        self.assertIn("ADHD MODE ACTIVE", self.run_session_start().stdout)
        # Captured public INSTALL.zh-CN.md line 165, unchanged from the document.
        document = "该钩子只在标志文件存在时触发，因此仅安装插件不会改变任何行为。“stop adhd mode”仍可在当前会话中将其关闭。"
        prefix = "\ub2e4\uc74c \uc124\uce58 \ubb38\uc11c \ubb38\uc7a5\uc744 \uc124\uba85\ud574\uc918:\n"
        for quoted in (document, document.replace("“", '"').replace("”", '"')):
            with self.subTest(document=quoted):
                result = self.run_hook(prefix + quoted)
                self.assertEqual(0, result.returncode, result.stderr)
                self.assertFalse(self.marker().exists())
                self.assertIn("always-on preference is ON", result.stdout)

    def test_old_off_marker_survives_another_session_write_and_resume(self):
        (self.config_dir / ".i-have-adhd-always").touch()
        self.assertIn("ADHD MODE ACTIVE", self.run_session_start().stdout)
        stopped = self.run_hook("stop adhd mode")
        self.assertEqual(0, stopped.returncode, stopped.stderr)
        self.assertTrue(self.marker().exists())
        os.utime(self.marker(), (1, 1))

        other = self.run_hook("normal mode", session_id="session-two")
        self.assertEqual(0, other.returncode, other.stderr)
        self.assertTrue(self.marker("session-two").exists())
        self.assertTrue(self.marker().exists())
        resumed = self.run_session_start(source="resume")
        self.assertEqual(0, resumed.returncode, resumed.stderr)
        self.assertEqual("", resumed.stdout)
        self.assertTrue(self.marker().exists())

    def test_stale_loaded_signal_reports_prior_output_without_claiming_latest_delivery(self):
        (self.config_dir / ".i-have-adhd-always").touch()
        self.assertIn("ADHD MODE ACTIVE", self.run_session_start().stdout)
        loaded = self.config_dir / ".i-have-adhd-loaded-session-one"
        self.assertEqual(b"", loaded.read_bytes())
        # Represent a retained old output signal. Actual Windows deny-delete
        # behavior is a separate host reproduction, not this fixture's claim.
        os.utime(loaded, (1, 1))
        result = self.run_hook("hello")
        self.assertEqual(0, result.returncode, result.stderr)
        context = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("always-on preference is ON", context)
        self.assertIn("previous SessionStart wrote the ruleset locally", context)
        self.assertIn("does not verify delivery after the latest resume or compaction", context)
        self.assertNotIn("ADHD MODE ACTIVE", context)

    def test_the_reminder_is_silent_without_opt_in(self):
        # The reminder carries no ruleset and requires an explicit opt-in.
        result = self.run_hook("hello")

        self.assertEqual(0, result.returncode)
        self.assertEqual("", result.stdout)

    def test_the_reminder_is_silent_for_a_session_turned_off(self):
        (self.config_dir / ".i-have-adhd-always").touch()
        self.marker().touch()

        result = self.run_hook("hello")

        self.assertEqual(0, result.returncode)
        self.assertEqual("", result.stdout)

    def test_the_reminder_is_valid_hook_output(self):
        (self.config_dir / ".i-have-adhd-always").touch()
        self.assertIn("ADHD MODE ACTIVE", self.run_session_start().stdout)

        result = self.run_hook("hello")

        payload = json.loads(result.stdout)
        self.assertEqual(
            "UserPromptSubmit", payload["hookSpecificOutput"]["hookEventName"]
        )

    def test_a_session_id_that_is_not_a_plain_token_is_refused(self):
        # The id names a file. One carrying separators would place the marker
        # outside the config directory.
        (self.config_dir / ".i-have-adhd-always").touch()

        result = self.run_hook("stop adhd mode", session_id="../escaped")

        self.assertEqual(0, result.returncode)
        self.assertEqual("", result.stdout)
        self.assertEqual([], list(self.config_dir.glob(".i-have-adhd-off-*")))

    def test_hook_uses_shell_free_node_exec_form(self):
        config = json.loads((ROOT / "hooks" / "hooks.json").read_text())
        hook = config["hooks"]["UserPromptSubmit"][0]["hooks"][0]

        self.assertEqual("node", hook["command"])
        self.assertEqual(
            ["${CLAUDE_PLUGIN_ROOT}/hooks/session-state.mjs"],
            hook["args"],
        )


if __name__ == "__main__":
    unittest.main()
