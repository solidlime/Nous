import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));

export default {
  root: path.resolve(__dirname),
  publicDir: "public",
  base: "/static-next/",
  esbuild: { jsx: "automatic", jsxImportSource: "preact" },
  build: {
    outDir: path.resolve(__dirname, "../nous/api/http/static-next"),
    emptyOutDir: true,
    cssCodeSplit: false,
    rollupOptions: {
      input: path.resolve(__dirname, "src/main.tsx"),
      output: {
        entryFileNames: "app.js",
        chunkFileNames: "chunks/[name]-[hash].js",
        assetFileNames: (assetInfo: { names?: string[] }) =>
          assetInfo.names?.some((n) => n.endsWith(".css")) ? "next.css" : "assets/[name]-[hash][extname]",
      },
    },
  },
};
