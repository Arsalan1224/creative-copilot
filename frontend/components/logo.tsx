import { Bot } from "lucide-react";

export function Logo({ size }: { size: number }) {
  return (
    <span
      className="inline-flex shrink-0 items-center justify-center bg-linear-to-br from-[#8b5cf6] to-[#4f46e5] text-white"
      style={{ width: size, height: size, borderRadius: size * 0.25 }}
      aria-hidden
    >
      <Bot size={size * 0.66} />
    </span>
  );
}
