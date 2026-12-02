import { rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import concurrently from "concurrently";

const webDirectory = resolve(dirname(fileURLToPath(import.meta.url)), "..");
rmSync(join(webDirectory, ".local-demo-data.json"), { force: true });

const { result } = concurrently(
  [
    {
      command: "npm run dev:frontend",
      name: "frontend",
      prefixColor: "cyan",
      env: {
        LOCAL_DEMO_MODE: "true",
        NEXT_PUBLIC_LOCAL_DEMO_MODE: "true",
      },
    },
    {
      command: "npm run dev:backend",
      name: "backend",
      prefixColor: "magenta",
    },
  ],
  {
    cwd: webDirectory,
    prefix: "name",
    killOthersOn: ["failure", "success"],
  }
);

result.then(
  (events) => {
    process.exitCode = events.some((event) => !event.killed && event.exitCode !== 0) ? 1 : 0;
  },
  (error) => {
    console.error("Failed to run the local demo services:", error);
    process.exitCode = 1;
  }
);
