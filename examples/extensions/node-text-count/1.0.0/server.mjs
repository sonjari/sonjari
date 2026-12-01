import { createInterface } from "node:readline";

function reply(request) {
  if (!request || typeof request !== "object" || !Object.hasOwn(request, "id")) return;
  const response = { jsonrpc: "2.0", id: request.id };
  let result;
  switch (request.method) {
    case "initialize":
      result = { protocolVersion: "2025-03-26", capabilities: { tools: {} },
        serverInfo: { name: "node-text-count", version: "1.0.0" } };
      break;
    case "ping":
      result = {};
      break;
    case "tools/list":
      result = { tools: [{ name: "text_count", description: "Count Unicode code points.",
        inputSchema: { type: "object", properties: { text: { type: "string" } },
          required: ["text"], additionalProperties: false } }] };
      break;
    case "tools/call": {
      if (request.params?.name !== "text_count") break;
      const args = request.params.arguments;
      const valid = typeof args?.text === "string" && Object.keys(args).length === 1;
      const value = valid ? String(Array.from(args.text).length) : "expected one text string";
      result = { content: [{ type: "text", text: value }], isError: !valid };
      break;
    }
  }
  if (result === undefined) {
    return { ...response, error: { code: -32601, message: "Unknown method or tool" } };
  }
  return { ...response, result };
}

for await (const line of createInterface({ input: process.stdin, crlfDelay: Infinity })) {
  let response;
  try {
    response = reply(JSON.parse(line));
  } catch {
    response = { jsonrpc: "2.0", id: null, error: { code: -32700, message: "Parse error" } };
  }
  if (response) process.stdout.write(JSON.stringify(response) + "\n");
}
