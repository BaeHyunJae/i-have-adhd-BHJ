// Where the always-on flag lives, shared by the SessionStart and UserPromptSubmit
// hooks. Session state (OFF markers, the loaded signal) sits beside the flag, so
// both hooks must resolve the same directory or a "stop adhd mode" recorded by
// one is never seen by the other. Claude Code and Codex look in
// $CLAUDE_CONFIG_DIR (default ~/.claude); Copilot sessions pass
// I_HAVE_ADHD_CLIENT=copilot and look in $COPILOT_HOME (default ~/.copilot).
// When CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1 strips CLAUDE_CONFIG_DIR in Claude
// Code, the parent directory of /plugins/cache/ is checked before ~/.claude.

import fs from "node:fs";
import os from "node:os";
import path from "node:path";

export function resolveFlagPath(scriptDir) {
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
