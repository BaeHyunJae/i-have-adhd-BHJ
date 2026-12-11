// SessionStart hook: injects the full i-have-adhd ruleset when the user has
// opted in by creating a .i-have-adhd-always flag. Claude Code and Codex
// look in $CLAUDE_CONFIG_DIR (default ~/.claude); Copilot sessions (VS Code,
// Copilot CLI) pass I_HAVE_ADHD_CLIENT=copilot and look in $COPILOT_HOME
// (default ~/.copilot). When CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1 strips
// CLAUDE_CONFIG_DIR in Claude Code, fall back to the parent directory of
// /plugins/cache/ before ~/.claude. Never blocks session start: any failure
// exits 0.
//
// Runs under Node so it works on macOS, Linux, and Windows. The shared
// launcher of each harness starts this module from the plugin-root
// environment rather than relying on platform-specific shell expansion for
// the script path. Native sh and PowerShell implementations remain available
// as fallbacks.

import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Reading the payload is what lets this hook tell one session from another. A
// TTY means a manual run with no payload to read, where a blocking read hangs.
function readSessionId() {
  if (process.stdin.isTTY) return "";
  try {
    const raw = fs.readFileSync(0, "utf8");
    const id = raw ? JSON.parse(raw).session_id : "";
    return typeof id === "string" && /^[A-Za-z0-9._-]{1,128}$/.test(id) ? id : "";
  } catch {
    return "";
  }
}

function resolveFlagPath(scriptDir) {
  if (process.env.I_HAVE_ADHD_CLIENT === "copilot") {
    const copilotDir =
      process.env.COPILOT_HOME || path.join(os.homedir(), ".copilot");
    return path.join(copilotDir, ".i-have-adhd-always");
  }

  if (process.env.CLAUDE_CONFIG_DIR) {
    return path.join(process.env.CLAUDE_CONFIG_DIR, ".i-have-adhd-always");
  }

  const isCodexOnly =
    Boolean(process.env.PLUGIN_ROOT) && !process.env.CLAUDE_PLUGIN_ROOT;
  if (!isCodexOnly) {
    const marker = `${path.sep}plugins${path.sep}cache${path.sep}`;
    const index = scriptDir.indexOf(marker);
    if (index > 0) {
      const cacheFlag = path.join(
        scriptDir.slice(0, index),
        ".i-have-adhd-always",
      );
      if (fs.existsSync(cacheFlag)) return cacheFlag;
    }
  }

  return path.join(os.homedir(), ".claude", ".i-have-adhd-always");
}

try {
  // Resolve SKILL.md relative to this script's own location, not a trusted env var.
  const scriptDir = path.dirname(fileURLToPath(import.meta.url));
  const flagPath = resolveFlagPath(scriptDir);
  // Session state lives where the UserPromptSubmit hook keeps it, whichever
  // directory the flag was found in, so both hooks name the same files.
  const claudeDir = process.env.CLAUDE_CONFIG_DIR || path.join(os.homedir(), ".claude");
  const sessionId = readSessionId();
  const loadedPath = sessionId ? path.join(claudeDir, ".i-have-adhd-loaded-" + sessionId) : "";
  let clearFailed = false;

  // Every attributed SessionStart replaces the previous output signal, even
  // when this start is suppressed. Never reuse evidence from an older start.
  if (loadedPath) {
    try {
      fs.unlinkSync(loadedPath);
    } catch (error) {
      if (error.code !== "ENOENT") clearFailed = true;
    }
  }

  // Only fire when the user has opted in.
  if (!fs.existsSync(flagPath)) process.exit(0);

  // This event also fires on resume and compaction, so it re-injects mid-session.
  // Without this check that re-injection re-asserts ADHD MODE ACTIVE after the
  // user has said "stop adhd mode", reversing a choice the banner promises holds
  // for the session. The UserPromptSubmit hook records the phrase; an unreadable
  // payload leaves no session to check and injects as before.
  if (sessionId && fs.existsSync(path.join(claudeDir, ".i-have-adhd-off-" + sessionId))) {
    process.exit(0);
  }

  const skillPath = path.join(scriptDir, "..", "skills", "i-have-adhd", "SKILL.md");
  if (!fs.existsSync(skillPath)) process.exit(0);

  // Strip a leading YAML frontmatter block (--- ... --- at the very top of file).
  // The body group is optional so an empty block (`---` directly followed by
  // `---`) is stripped too; requiring a newline before the closing delimiter left
  // that case unmatched here while the sh and PowerShell hooks stripped it.
  // Prefer the empty block so a later body delimiter cannot replace its closer.
  const body = fs
    .readFileSync(skillPath, "utf8")
    .replace(
      /^---[^\S\r\n]*\r?\n(?:[\s\S]*?\r?\n)??---[^\S\r\n]*(?:\r?\n|$)/,
      "",
    )
    .replace(/(?:\r?\n)+$/, "");

  const text =
    "ADHD MODE ACTIVE (always-on). The ruleset below applies to every response. " +
    '"stop adhd mode" turns it off for this session; ' +
    `delete ${flagPath} to turn always-on off for good.\n\n${body}\n`;

  // Copilot only consumes a JSON object with additionalContext from a
  // sessionStart hook and ignores plain stdout; Claude Code and Codex take the
  // plain text as context.
  process.stdout.on("error", () => process.exit(0));
  process.stdout.write(
    process.env.I_HAVE_ADHD_CLIENT === "copilot"
      ? `${JSON.stringify({ additionalContext: text })}\n`
      : text,
    (error) => {
      if (error || !loadedPath || clearFailed) return;
      // This records successful local output, not acceptance by the host/model.
      try {
        fs.writeFileSync(loadedPath, "", { flag: "wx", mode: 0o600 });
      } catch {
        // Without a persisted signal the reminder must stay silent.
      }
    },
  );
} catch {
  // Never block session start.
  process.exit(0);
}