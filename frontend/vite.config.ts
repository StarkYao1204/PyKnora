import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";

// 开发时把 /api 代理到本机后端 8000。
// 如需指向其他地址（例如 LAN nginx），用 VITE_PROXY_TARGET 覆盖。
const target = process.env.VITE_PROXY_TARGET || "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [vue()],
  define: {
    // 构建时间戳，用于界面展示，确认加载的不是缓存旧版。
    __BUILD_TIME__: JSON.stringify(new Date().toISOString().slice(0, 16).replace("T", " ")),
  },
  server: {
    port: 5173,
    host: "0.0.0.0",
    proxy: {
      "/api": {
        target,
        changeOrigin: true,
      },
    },
  },
});
