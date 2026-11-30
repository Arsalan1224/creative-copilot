import type { NextConfig } from "next";

// "export" builds plain files that any static host can serve: no Node server needed.
const config: NextConfig = { output: "export" };

export default config;
