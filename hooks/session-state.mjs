// UserPromptSubmit hook: keeps "stop adhd mode" in force for the rest of the
// session, and reports the preference and prior local rules output per prompt.
//
// Why: the SessionStart hook's matcher covers `compact`, so a compaction
// re-injects the ruleset and re-asserts ADHD MODE ACTIVE. The banner
// promises the phrase turns the mode off "for this session", but nothing
// recorded that the user said it, so the promise held only until the next
// compaction silently reversed it. Recording the phrase is the only way the
// SessionStart hook can honour it — a hook that never sees a prompt cannot know.
//
// State is one marker file per session, so a session that turns the mode off
// never silences another one running beside it. A fresh session takes a new id
// and so cannot carry a marker, which is why there is no source branch here.
//
// The loaded marker records previous local SessionStart output. Clearing it can
// fail, and local output does not prove host delivery after a later restore.
// The reminder must preserve that distinction rather than assert current delivery.
//
// Runs under Node for the same reason as always-on.mjs: no POSIX shell needed.
// Never blocks a prompt: any failure exits 0 and emits nothing.

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { resolveFlagPath } from "./flag-path.mjs";

// The phrases SKILL.md names as turning the ruleset off.
const OFF_PHRASES = /\b(?:stop adhd mode|normal mode)\b/i;
// Re-enabling is the skill's own invocation, the one way the docs describe.
// Claude Code wraps a user-invoked skill in a <command-name> envelope, and it
// names a plugin-provided skill there as `/<plugin>:<skill>` — observed as
// `<command-name>/i-have-adhd:i-have-adhd</command-name>`. Matching the bare name
// alone misses that form, and so does a leading-whitespace pattern, because the
// character before the slash is the envelope's `>`. Both shapes are named here.
const ON_PHRASES =
  /<command-name>\s*\/?(?:i-have-adhd:)?i-have-adhd\s*<\/command-name>|(?:^|\s)\/(?:i-have-adhd:)?i-have-adhd\b/i;

// A session id names a file, so refuse anything that is not the plain token
// shape Claude Code uses. Without this a crafted id could walk out of the
// config directory.
const SESSION_ID = /^[A-Za-z0-9._-]{1,128}$/;

function readPayload() {
  // A TTY means this was run by hand; there is no payload to read and a blocking
  // read would hang.
  if (process.stdin.isTTY) return null;
  try {
    const raw = fs.readFileSync(0, "utf8");
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

// Quoted and fenced text is discussion about the phrase, not the phrase. This
// hook's whole job is to believe the user, so it must not believe a code sample.
function stripQuotedText(prompt) {
  return prompt
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/`[^`]*`/g, " ")
    .replace(/"[^"]*"/g, " ")
    .replace(/“[^”]*”/g, " ");
}

function removeMarker(markerPath) {
  try {
    fs.unlinkSync(markerPath);
  } catch {
    // Absent is the desired state; anything else is not worth blocking a prompt.
  }
}

function writeMarker(markerPath) {
  // The marker is a fact, not data: nothing reads its contents, so it is empty
  // and its own existence is the whole signal. `wx` is what makes that safe —
  // it fails rather than following a symlink someone else left at the path, and
  // fails again if the marker is already there, so neither case needs a branch.
  try {
    fs.writeFileSync(markerPath, "", { flag: "wx", mode: 0o600 });
  } catch {
    // Already recorded, a symlink, or an unwritable directory. Nothing to do.
  }
}

try {
  const payload = readPayload();
  const prompt = typeof payload?.prompt === "string" ? payload.prompt : "";
  const sessionId = typeof payload?.session_id === "string" ? payload.session_id : "";
  if (!SESSION_ID.test(sessionId)) process.exit(0);

  // Resolve the flag exactly as the SessionStart hook does and keep session
  // state beside it; otherwise a scrubbed CLAUDE_CONFIG_DIR sends this hook to
  // ~/.claude while the SessionStart hook reads the real config directory.
  const alwaysPath = resolveFlagPath(path.dirname(fileURLToPath(import.meta.url)));
  const claudeDir = path.dirname(alwaysPath);
  const markerPrefix = ".i-have-adhd-off-";
  const markerPath = path.join(claudeDir, markerPrefix + sessionId);
  const loadedPath = path.join(claudeDir, ".i-have-adhd-loaded-" + sessionId);

  const spoken = stripQuotedText(prompt);
  if (ON_PHRASES.test(spoken)) {
    removeMarker(markerPath);
  } else if (OFF_PHRASES.test(spoken)) {
    writeMarker(markerPath);
  }

  // Mention prior local output only while opted in and without a saved OFF.
  // The signal does not establish delivery after the latest restore.
  let loaded = false;
  try {
    const signal = fs.lstatSync(loadedPath);
    loaded = signal.isFile() && signal.size === 0;
  } catch {
    // A missing or unreadable signal cannot establish prior SessionStart output.
  }
  const active = fs.existsSync(alwaysPath) && !fs.existsSync(markerPath) && loaded;
  if (!active) process.exit(0);

  process.stdout.write(
    JSON.stringify({
      hookSpecificOutput: {
        hookEventName: "UserPromptSubmit",
        additionalContext:
          "i-have-adhd always-on preference is ON and this session has no saved OFF marker. " +
          "A previous SessionStart wrote the ruleset locally; this reminder does not verify delivery after the latest resume or compaction. " +
          "Apply the complete canonical ruleset if it is present in context.",
      },
    }),
  );
} catch {
  // Never block a prompt.
  process.exit(0);
}
