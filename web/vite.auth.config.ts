import { defineConfig } from "vite"
import react from "@vitejs/plugin-react"
import tailwindcss from "@tailwindcss/vite"

export default defineConfig({
  base: "/static/auth/",
  publicDir: false,
  plugins: [react(), tailwindcss()],
  build: {
    outDir: "../ui/static/auth",
    emptyOutDir: true,
    rollupOptions: { input: "auth.html" },
  },
})
