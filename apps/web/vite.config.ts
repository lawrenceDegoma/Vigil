/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

export default defineConfig(({ mode, command }) => {
  const env = loadEnv(mode, ".", "VITE_");
  // The local test login (password, seeded fake users) must never reach a real build.
  if (command === "build" && env.VITE_DEV_LOGIN) {
    throw new Error("VITE_DEV_LOGIN is for the local dev server only; unset it to build");
  }
  return {
    base: "./", // served from a sub-path (GitHub Pages /Vigil/app/); routes live in the hash
    plugins: [react()],
    server: { port: 5173, strictPort: true, host: "localhost" },
    build: { sourcemap: false },
    test: { include: ["tests/**/*.test.ts"], environment: "node" },
  };
});
