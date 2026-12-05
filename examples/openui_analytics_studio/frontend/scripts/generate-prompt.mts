// Writes the OpenUI system prompt for the chat component library to the backend.
// Run `npm run prompt` after upgrading @openuidev/react-ui; CI checks it is current.
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { openuiChatLibrary } from "@openuidev/react-ui/genui-lib";
import { openuiChatPromptOptions } from "@openuidev/react-ui/genui-lib/prompt-options";

const target = fileURLToPath(new URL("../../backend/openui_prompt.md", import.meta.url));
const prompt = `${openuiChatLibrary.prompt(openuiChatPromptOptions).trim()}\n`;

if (process.argv.includes("--check")) {
  if (readFileSync(target, "utf8").replace(/\r\n/g, "\n") !== prompt) {
    console.error("backend/openui_prompt.md is stale; run `npm run prompt`.");
    process.exit(1);
  }
  console.log("backend/openui_prompt.md is current.");
} else {
  writeFileSync(target, prompt);
  console.log(`Wrote ${prompt.length} characters to backend/openui_prompt.md.`);
}