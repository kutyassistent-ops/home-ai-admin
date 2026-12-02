import assert from "node:assert/strict";
import { build } from "esbuild";
import { test } from "node:test";

const bundled = await build({
  entryPoints: ["src/lib/network-overview.ts"],
  bundle: true,
  format: "esm",
  platform: "node",
  write: false,
});
const source = bundled.outputFiles[0].text;
const { buildNetworkDevices, normalizeNetworkIdentity } = await import(
  `data:text/javascript;base64,${Buffer.from(source).toString("base64")}`
);

test("normalizes IPs, hostnames, URLs, ports and MAC addresses", () => {
  assert.equal(normalizeNetworkIdentity(" HTTP://NAS.local.:8443/status "), "nas.local");
  assert.equal(normalizeNetworkIdentity("192.168.1.12:8080"), "192.168.1.12");
  assert.equal(normalizeNetworkIdentity("AA:BB:CC:DD:EE:FF"), "mac:aabbccddeeff");
  assert.equal(normalizeNetworkIdentity("2001:db8::1"), "2001:db8::1");
  assert.equal(normalizeNetworkIdentity("   "), null);
});

test("joins DHCP, server inventory and uptime through shared identities", () => {
  const devices = buildNetworkDevices(
    [{ address: "192.168.1.12", mac_address: "AA:BB:CC:DD:EE:FF", host_name: "nas", status: "bound" }],
    [{ id: "host-1", name: "NAS", address: "http://192.168.1.12:8443", kind: "linux", port: 22, enabled: true }],
    [{ id: "target-1", name: "nas", kind: "http", target: "https://nas.local/health", port: null, enabled: true, effective_status: "up", last_latency_ms: 24 }],
  );

  assert.equal(devices.length, 1);
  assert.equal(devices[0].unknown, false);
  assert.equal(devices[0].leases.length, 1);
  assert.equal(devices[0].hosts.length, 1);
  assert.equal(devices[0].uptimeTargets.length, 1);
  assert.equal(devices[0].address, "192.168.1.12");
});

test("marks DHCP devices absent from the server inventory as unknown", () => {
  const devices = buildNetworkDevices(
    [{ address: "192.168.1.88", mac_address: "00:11:22:33:44:55", host_name: "phone", status: "bound" }],
    [],
    [],
  );

  assert.equal(devices.length, 1);
  assert.equal(devices[0].unknown, true);
  assert.equal(devices[0].name, "phone");
});

test("recognizes the same DHCP device by MAC after its IP changes", () => {
  const devices = buildNetworkDevices(
    [
      { address: "192.168.1.40", mac_address: "00:11:22:33:44:55", host_name: "laptop" },
      { address: "192.168.1.41", mac_address: "00-11-22-33-44-55", host_name: "laptop" },
    ],
    [],
    [],
  );

  assert.equal(devices.length, 1);
  assert.equal(devices[0].leases.length, 2);
});

test("keeps unrelated records separate and does not mark server-only entries unknown", () => {
  const devices = buildNetworkDevices(
    [{ address: "192.168.1.10", status: "bound" }],
    [{ id: "host-2", name: "Storage", address: "192.168.1.20", kind: "nas", port: null, enabled: true }],
    [],
  );

  assert.equal(devices.length, 2);
  assert.equal(devices.find((device) => device.hosts.length)?.unknown, false);
  assert.equal(devices.find((device) => device.leases.length)?.unknown, true);
});
