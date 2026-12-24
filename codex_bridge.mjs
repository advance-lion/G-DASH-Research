import { Codex } from "@openai/codex-sdk";
import { mkdtemp, writeFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

// One local request on stdin. Never open a listening socket or read auth files.
const schema = (key, value) => ({
  type: "object", properties: { [key]: value },
  required: [key], additionalProperties: false
});
const bends = schema("bends", {
  type: "array", maxItems: 12, items: {
    type: "array", items: { type: "number" }, minItems: 2, maxItems: 2
  }
});
const review = schema("accept", { type: "boolean" });

async function main() {
  let raw = "";
  process.stdin.setEncoding("utf8");
  for await (const part of process.stdin) {
    raw += part;
    if (raw.length > 8000000) throw Error();
  }
  const {text, images} = JSON.parse(raw);
  if (typeof text !== "string" || !Array.isArray(images) ||
      ![0,2].includes(images.length)) throw Error();
  const dir = await mkdtemp(join(tmpdir(), "gdash-"));
  try {
    const input = [{type:"text", text:"Use only the supplied data. No tools. Return the requested JSON.\n"+text}];
    for (const [i, image] of images.entries()) {
      const path = join(dir, i+".png");
      await writeFile(path, Buffer.from(image, "base64"), {mode:0o600});
      input.push({type:"local_image", path});
    }
    const client = new Codex({
      codexPathOverride:process.env.GDASH_CODEX_BIN || undefined,
      config:{features:{shell_tool:false, multi_agent:false},mcp_servers:{}}
    });
    const thread = client.startThread({
      model:process.env.GDASH_CODEX_MODEL || undefined,
      workingDirectory:dir, skipGitRepoCheck:true,
      sandboxMode:"read-only", approvalPolicy:"never",
      networkAccessEnabled:false, webSearchMode:"disabled"
    });
    const turn = await thread.run(input, {
      outputSchema:images.length ? review : bends,
      signal:AbortSignal.timeout(120000)
    });
    const result = JSON.parse(turn.finalResponse);
    if (images.length ? typeof result.accept!=="boolean" :
        !Array.isArray(result.bends) || result.bends.length>12 ||
        !result.bends.every(p=>Array.isArray(p)&&p.length===2&&p.every(Number.isFinite)))
      throw Error();
    process.stdout.write(JSON.stringify(result));
  } finally {
    await rm(dir,{recursive:true,force:true});
  }
}
main().catch(e=>{
  const reason = String(e.message).match(/(?:401|403|429|invalid schema|not supported|not found|timed out|not logged in|connection failed|quota|stream disconnected|ENOENT)/i);
  console.error("Codex SDK request failed: "+(reason?.[0] || e.name)+". Check npm ci, codex login status and model access.");
  process.exitCode=1;
});

