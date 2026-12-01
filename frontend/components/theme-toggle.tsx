"use client";

import { Monitor, Moon, Sun } from "lucide-react";
import { useEffect, useState } from "react";

const THEMES = [
  { name: "light", label: "Light theme", icon: Sun },
  { name: "dark", label: "Dark theme", icon: Moon },
  { name: "system", label: "Same theme as the device", icon: Monitor },
];

export function ThemeToggle() {
  const [theme, setTheme] = useState<string | null>(null);

  useEffect(() => {
    setTheme(localStorage.getItem("theme") ?? "system");
  }, []);

  useEffect(() => {
    if (!theme) return;
    localStorage.setItem("theme", theme);
    const device = matchMedia("(prefers-color-scheme: dark)");
    const apply = () =>
      document.documentElement.classList.toggle(
        "dark",
        theme === "dark" || (theme === "system" && device.matches),
      );
    apply();
    device.addEventListener("change", apply);
    return () => device.removeEventListener("change", apply);
  }, [theme]);

  return (
    <div className="flex gap-0.5 rounded-xl border border-line p-1" role="group" aria-label="Theme">
      {THEMES.map(({ name, label, icon: Icon }) => (
        <button
          key={name}
          aria-label={label}
          aria-pressed={theme === name}
          onClick={() => setTheme(name)}
          className={`rounded-lg p-2 ${
            theme === name
              ? "bg-orange-50 text-orange-600 dark:bg-orange-950 dark:text-orange-400"
              : "text-soft hover:bg-hover"
          }`}
        >
          <Icon size={17} />
        </button>
      ))}
    </div>
  );
}
