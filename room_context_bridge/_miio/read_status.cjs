"use strict";

process.env.DEBUG = "";

function restrictDestination(host, port) {
  const dgram = require("node:dgram");
  const createSocket = dgram.createSocket;
  dgram.createSocket = function (...args) {
    const socket = createSocket.apply(this, args);
    const bind = socket.bind;
    const send = socket.send;
    const on = socket.on;
    const setBroadcast = socket.setBroadcast;
    // miio listens on all interfaces and may query unsolicited devices.
    socket.bind = function (...options) {
      if (options.length) throw new Error("unexpected bind");
      return host.startsWith("127.") ? bind.call(this, 0, "127.0.0.1") : bind.call(this);
    };
    socket.send = function (...options) {
      const index = options.findIndex(value => typeof value === "string");
      if (index < 1 || options[index] !== host || options[index - 1] !== port) {
        throw new Error("unexpected destination");
      }
      return send.apply(this, options);
    };
    socket.setBroadcast = function () {
      return setBroadcast.call(this, false);
    };
    socket.on = function (event, listener) {
      if (event === "message") {
        return on.call(this, event, (data, peer) => {
          if (peer.address === host && peer.port === port) listener(data, peer);
        });
      }
      return on.call(this, event, listener);
    };
    return socket;
  };
}

async function readStatus(network, {host, port, token}) {
  const ref = network.ref();
  try {
    const device = await network.findDeviceViaAddress({address: host, port, token});
    if (device.model !== "rockrobo.vacuum.v1") throw new Error();
    const response = await device.call("get_status", []);
    const status = response[0];
    if (!status || !Number.isInteger(status.battery) || status.battery < 0 || status.battery > 100 || !Number.isSafeInteger(status.state)) throw new Error();
    return {model: "rockrobo.vacuum.v1", battery: status.battery, state: status.state};
  } finally {
    ref.release();
  }
}

module.exports = {readStatus, restrictDestination};

if (require.main === module) {
  let input = "";
  process.stdin.setEncoding("utf8");
  process.stdin.on("data", chunk => { input += chunk; });
  process.stdin.on("end", async () => {
    try {
      const config = JSON.parse(input);
      if (require("node:net").isIP(config.host) !== 4 || config.host === "0.0.0.0" || Number(config.host.split(".")[0]) >= 224 || config.host.endsWith(".255") || !Number.isInteger(config.port) || config.port < 1 || config.port > 65535) throw new Error();
      restrictDestination(config.host, config.port);
      const result = await readStatus(require("miio/lib/network"), config);
      process.stdout.write(JSON.stringify(result));
    } catch {
      process.exitCode = 1;
    }
  });
}
