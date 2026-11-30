"use client";

import { useEffect, useState } from "react";

const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

// Temporary: proves the page can reach the API until the chat replaces it.
export default function ApiStatus() {
  const [status, setStatus] = useState("checking…");

  useEffect(() => {
    fetch(`${API_URL}/health`)
      .then((response) => response.json())
      .then((checks: Record<string, string>) =>
        setStatus(
          Object.entries(checks)
            .map(([name, value]) => `${name} ${value}`)
            .join(", "),
        ),
      )
      .catch(() => setStatus("not reachable"));
  }, []);

  return <p>API: {status}</p>;
}
