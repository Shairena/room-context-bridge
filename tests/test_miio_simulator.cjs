"use strict";
const assert = require("node:assert/strict");
const {spawn} = require("node:child_process");
const dgram = require("node:dgram");
const path = require("node:path");
const {test} = require("node:test");
const Packet = require("../room_context_bridge/_miio/node_modules/miio/lib/packet");
const {readStatus} = require("../room_context_bridge/_miio/read_status.cjs");

test("real miIO client reads a synthetic loopback vacuum", {timeout: 30000}, async () => {
  const server = dgram.createSocket("udp4");
  const fakeToken = Buffer.from("0123456789abcdef0123456789abcdef", "hex");
  const methods = [];
  let model = "rockrobo.vacuum.v1";
  server.on("message", (message, peer) => {
    if (message.length === 32) {
      const reply = Buffer.alloc(32, 0xff);
      reply.writeUInt16BE(0x2131, 0);
      reply.writeUInt16BE(32, 2);
      reply.writeUInt32BE(0, 4);
      reply.writeUInt32BE(12345, 8);
      reply.writeUInt32BE(123, 12);
      server.send(reply, peer.port, peer.address);
      return;
    }
    const packet = new Packet();
    packet.token = fakeToken;
    packet.raw = message;
    const request = JSON.parse(packet.data.toString("utf8").replace(/\0+$/, ""));
    methods.push(request.method);
    let result;
    if (request.method === "miIO.info") result = {model};
    else if (request.method === "get_status") result = [{battery: 82, state: 8}];
    else if (request.method === "get_consumable") result = [{}];
    else result = ["unexpected_method"];
    packet.data = Buffer.from(JSON.stringify({id: request.id, result}));
    server.send(packet.raw, peer.port, peer.address);
  });
  await new Promise(resolve => server.bind(0, "127.0.0.1", resolve));
  const port = server.address().port;
  const originalCreateSocket = dgram.createSocket;
  dgram.createSocket = function (...args) {
    const socket = originalCreateSocket.apply(this, args);
    const bind = socket.bind;
    const send = socket.send;
    socket.bind = function (...bindArgs) {
      return bindArgs.length ? bind.apply(this, bindArgs) : bind.call(this, 0, "127.0.0.1");
    };
    socket.send = function (...sendArgs) {
      const destination = sendArgs.find(value => typeof value === "string");
      if (destination !== "127.0.0.1") throw new Error("non-loopback miIO destination");
      return send.apply(this, sendArgs);
    };
    return socket;
  };
  try {
    const network = require("../room_context_bridge/_miio/node_modules/miio/lib/network");
    const result = await readStatus(network, {host: "127.0.0.1", port, token: fakeToken.toString("hex")});
    assert.deepEqual(result, {model: "rockrobo.vacuum.v1", battery: 82, state: 8});
    assert(methods.includes("miIO.info"));
    assert(methods.includes("get_status"));
    assert(methods.every(method => ["miIO.info", "get_status", "get_consumable"].includes(method)));
    const code = "import json,sys; from room_context_bridge.vacuum_sources import read_xiaomi; v=json.load(sys.stdin); print(json.dumps(read_xiaomi(v['host'],v['token'],port=v['port'])))";
    const child = spawn(process.env.ROOM_CONTEXT_TEST_PYTHON || "python", ["-B", "-c", code], {
      cwd: path.join(__dirname, ".."), stdio: ["pipe", "pipe", "pipe"]
    });
    let output = "";
    let errors = "";
    child.stdout.on("data", chunk => { output += chunk; });
    child.stderr.on("data", chunk => { errors += chunk; });
    child.stdin.end(JSON.stringify({host: "127.0.0.1", port, token: fakeToken.toString("hex")}));
    const exit = await new Promise((resolve, reject) => {
      child.on("error", reject);
      child.on("close", resolve);
    });
    assert.equal(exit, 0, errors);
    const pythonResult = JSON.parse(output);
    assert.equal(pythonResult.battery_percent, 82);
    assert.equal(pythonResult.state_code, 8);
    assert.equal(pythonResult.map, null);
    assert.equal(pythonResult.pose, null);
    assert(!output.includes(fakeToken.toString("hex")));
    assert(methods.every(method => ["miIO.info", "get_status", "get_consumable"].includes(method)));

    const mcpCode = [
      "import asyncio,json,os,sys",
      "from mcp import Client,StdioServerParameters",
      "config=json.load(sys.stdin)",
      "env={k:os.environ[k] for k in ('PATH','SYSTEMROOT','WINDIR','TEMP','TMP','USERPROFILE') if k in os.environ}",
      "env.update(ROOM_CONTEXT_VACUUM_SOURCE='xiaomi',ROOM_CONTEXT_XIAOMI_HOST=config['host'],ROOM_CONTEXT_XIAOMI_PORT=str(config['port']),ROOM_CONTEXT_XIAOMI_TOKEN=config['token'])",
      "async def main():",
      " async with Client(StdioServerParameters(command=sys.executable,args=['-B','-m','room_context_bridge.mcp_server'],cwd=os.getcwd(),env=env)) as client:",
      "  result=await client.call_tool('get_vacuum_observation',{})",
      "  print(next(block.text for block in result.content if hasattr(block,'text')))",
      "asyncio.run(main())"
    ].join("\n");
    const mcp = spawn(process.env.ROOM_CONTEXT_TEST_PYTHON || "python", ["-B", "-c", mcpCode], {
      cwd: path.join(__dirname, ".."), stdio: ["pipe", "pipe", "pipe"]
    });
    let mcpOutput = "";
    let mcpErrors = "";
    mcp.stdout.on("data", chunk => { mcpOutput += chunk; });
    mcp.stderr.on("data", chunk => { mcpErrors += chunk; });
    mcp.stdin.end(JSON.stringify({host: "127.0.0.1", port, token: fakeToken.toString("hex")}));
    const mcpExit = await new Promise((resolve, reject) => {
      mcp.on("error", reject);
      mcp.on("close", resolve);
    });
    assert.equal(mcpExit, 0, mcpErrors);
    const mcpResult = JSON.parse(mcpOutput);
    assert.equal(mcpResult.reading.battery_percent, 82);
    assert.equal(mcpResult.reading.map_availability, "unknown");
    assert(!mcpOutput.includes(fakeToken.toString("hex")));
    assert(!mcpErrors.includes(fakeToken.toString("hex")));
    assert(methods.every(method => ["miIO.info", "get_status", "get_consumable"].includes(method)));

    model = "lumi.gateway.v3";
    const start = methods.length;
    const gateway = spawn(process.env.ROOM_CONTEXT_TEST_PYTHON || "python", ["-B", "-c", code], {
      cwd: path.join(__dirname, ".."), stdio: ["pipe", "pipe", "pipe"]
    });
    let gatewayOutput = "";
    let gatewayErrors = "";
    gateway.stdout.on("data", chunk => { gatewayOutput += chunk; });
    gateway.stderr.on("data", chunk => { gatewayErrors += chunk; });
    gateway.stdin.end(JSON.stringify({host: "127.0.0.1", port, token: fakeToken.toString("hex")}));
    const gatewayExit = await new Promise((resolve, reject) => {
      gateway.on("error", reject);
      gateway.on("close", resolve);
    });
    assert.notEqual(gatewayExit, 0);
    assert(!gatewayOutput.includes(fakeToken.toString("hex")));
    assert(!gatewayErrors.includes(fakeToken.toString("hex")));
    const gatewayMethods = methods.slice(start);
    assert(gatewayMethods.includes("miIO.info"));
    assert(gatewayMethods.every(method => method === "miIO.info"));
  } finally {
    dgram.createSocket = originalCreateSocket;
    server.close();
  }
});
