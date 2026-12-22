import { defineConfig } from "vite"
import tailwindcss from "@tailwindcss/vite"

export default defineConfig({
  plugins: [tailwindcss()],
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: {
    outDir: "dist",
    lib: {
      entry: "src/main.tsx",
      name: "CoachReview",
      formats: ["iife"],
      fileName: () => "review.js",
      cssFileName: "review",
    },
  },
})
