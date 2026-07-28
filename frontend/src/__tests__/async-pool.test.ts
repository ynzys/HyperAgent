import { describe, expect, it } from "vitest";
import { forEachWithConcurrency } from "../async-pool";

function deferred() {
  let resolve!: () => void;
  const promise = new Promise<void>((resolvePromise) => { resolve = resolvePromise; });
  return { promise, resolve };
}

describe("forEachWithConcurrency", () => {
  it("limits active tasks while completing every item", async () => {
    const gates = [deferred(), deferred(), deferred()];
    let active = 0;
    let maximum = 0;
    const completed: number[] = [];
    const work = forEachWithConcurrency(gates, 2, async (gate, index) => {
      active += 1;
      maximum = Math.max(maximum, active);
      await gate.promise;
      active -= 1;
      completed.push(index);
    });

    await Promise.resolve();
    expect(maximum).toBe(2);
    gates[0].resolve();
    await Promise.resolve();
    gates[1].resolve();
    gates[2].resolve();
    await work;

    expect(maximum).toBe(2);
    expect(completed).toHaveLength(3);
  });
});
