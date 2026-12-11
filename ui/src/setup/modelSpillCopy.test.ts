import { afterEach, expect, it } from "vitest";
import { setLangForTest } from "../i18n";
import { appliedModelSpeed, appliedModelSpill } from "./setupApi";

afterEach(() => setLangForTest("ko"));

it("keeps a slow but working split model and reports measured numbers in English", () => {
  setLangForTest("en");
  const applied = { ok: true, bench: { ok: true, tokens_per_sec: 7.5 }, spill: { cpu_gib: 4.2, gpu_share: 0.78 } };
  expect(appliedModelSpeed(applied)).toBe("Measured: 7.5 tokens/s");
  expect(appliedModelSpill(applied)).toBe("4.2 GiB spilled into system RAM. This may be slower.");
  expect(appliedModelSpill({ ...applied, ok: false })).toBe("");
});
