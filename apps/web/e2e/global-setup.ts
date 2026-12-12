import { execFileSync } from "node:child_process";

export default function globalSetup() {
  // Fresh fake household for every run (tests change alert states).
  execFileSync("./scripts/dev-seed.sh", { stdio: "inherit" });
}
