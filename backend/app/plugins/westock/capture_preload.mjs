import { writeFileSync } from "node:fs";

const capturePath = process.env.WESTOCK_CAPTURE_PATH;
const captured = [];
const originalFetch = globalThis.fetch;

function persist() {
  if (!capturePath) return;
  try {
    writeFileSync(capturePath, JSON.stringify(captured), { encoding: "utf8", mode: 0o600 });
  } catch {
    // The Python caller reports a missing/invalid capture file.
  }
}

if (capturePath && typeof originalFetch === "function") {
  globalThis.fetch = async (...args) => {
    const response = await originalFetch(...args);
    try {
      const payload = await response.clone().json();
      if (
        payload &&
        typeof payload === "object" &&
        Object.prototype.hasOwnProperty.call(payload, "code")
      ) {
        captured.push(payload);
        persist();
      }
    } catch {
      // Ignore telemetry and non-JSON responses; the CLI still handles them normally.
    }
    return response;
  };
}

process.on("beforeExit", persist);
process.on("exit", persist);
