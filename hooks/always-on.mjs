// SessionStart hook: injects the full i-have-adhd ruleset when the user has
// opted in by creating $CLAUDE_CONFIG_DIR/.i-have-adhd-always (default ~/.claude).
// Never blocks session start: any failure exits 0.
//
// Runs under Node so it works on macOS, Linux, and Windows. The shared Claude
// Code/Codex hook launches this module from the plugin-root environment rather
// than relying on platform-specific shell expansion for the script path.
// Native sh and PowerShell implementations remain available as fallbacks.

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

try {
  const claudeDir = process.env.CLAUDE_CONFIG_DIR || path.join(os.homedir(), ".claude");
  const flagPath = path.join(claudeDir, ".i-have-adhd-always");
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

  // Resolve SKILL.md relative to this script's own location, not a trusted env var.
  const scriptDir = path.dirname(fileURLToPath(import.meta.url));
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

  process.stdout.on("error", () => process.exit(0));
  process.stdout.write(
    "ADHD MODE ACTIVE (always-on). The ruleset below applies to every response. " +
      '"stop adhd mode" turns it off for this session; ' +
      `delete ${flagPath} to turn always-on off for good.\n\n${body}\n`,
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
