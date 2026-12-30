import test from "node:test";
import assert from "node:assert/strict";
import { createApp } from "../.test-build/app.js";

test("/kullanim explains the confidence levels and carries the legal notice", async () => {
  const app = createApp({ store: { all: async () => [], first: async () => null } });
  const res = await app.request("http://localhost/kullanim");
  assert.equal(res.status, 200);
  const html = await res.text();
  for (const text of ["hukuki tavsiye değildir", "(high)", "(medium)", "(low)", "http://localhost/mcp"]) assert.ok(html.includes(text), text);
  assert.match(await (await app.request("http://localhost/")).text(), /href="\/kullanim"/);
});
