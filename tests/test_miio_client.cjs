"use strict";
const assert = require("node:assert/strict");
const dgram = require("node:dgram");
const {test} = require("node:test");
const {readStatus, restrictDestination} = require("../room_context_bridge/_miio/read_status.cjs");

test("only status is requested and the device is closed", async () => {
  const calls = [];
  const fake = {ref: () => ({release: () => calls.push("release")}), findDeviceViaAddress: async options => {
    calls.push(options);
    return {model: "rockrobo.vacuum.v1", call: async (...args) => {
      calls.push(args);
      return [{battery: 82, state: 8, token: "fake-secret"}];
    }};
  }};
  const result = await readStatus(fake, {host: "127.0.0.1", port: 32123, token: "fake-token"});
  assert.deepEqual(result, {model: "rockrobo.vacuum.v1", battery: 82, state: 8});
  assert.deepEqual(calls[1], ["get_status", []]);
  assert.equal(calls[2], "release");
  assert(!JSON.stringify(result).includes("fake-secret"));
});

test("unsupported device closes without a status request", async () => {
  let closed = false;
  const fake = {ref: () => ({release: () => { closed = true; }}), findDeviceViaAddress: async () => ({model: "other", call: () => { throw Error("unexpected"); }})};
  await assert.rejects(readStatus(fake, {host: "127.0.0.1", token: "fake-token"}));
  assert(closed);
});

test("loopback restriction binds locally and refuses nonlocal destinations", async () => {
  const original = dgram.createSocket;
  restrictDestination("127.0.0.1", 12345);
  const socket = dgram.createSocket("udp4");
  try {
    await new Promise(resolve => { socket.on("listening", resolve); socket.bind(); });
    assert.equal(socket.address().address, "127.0.0.1");
    assert.throws(() => socket.send(Buffer.from("x"), 0, 1, 12345, "192.0.2.1"), /unexpected destination/);
    assert.throws(() => socket.send(Buffer.from("x"), 0, 1, 9999, "127.0.0.1"), /unexpected destination/);
    const peers = [];
    socket.on("message", (data, peer) => peers.push(peer.address));
    socket.emit("message", Buffer.from("x"), {address: "192.0.2.1", port: 12345});
    socket.emit("message", Buffer.from("x"), {address: "127.0.0.1", port: 9999});
    socket.emit("message", Buffer.from("x"), {address: "127.0.0.1", port: 12345});
    assert.deepEqual(peers, ["127.0.0.1"]);
  } finally {
    socket.close();
    dgram.createSocket = original;
  }
});

test("library cannot enable UDP broadcast", () => {
  const original = dgram.createSocket;
  const settings = [];
  dgram.createSocket = () => ({
    bind() {}, send() {}, on() {}, setBroadcast(value) { settings.push(value); }
  });
  try {
    restrictDestination("192.0.2.127", 54321);
    dgram.createSocket("udp4").setBroadcast(true);
    assert.deepEqual(settings, [false]);
  } finally {
    dgram.createSocket = original;
  }
});
