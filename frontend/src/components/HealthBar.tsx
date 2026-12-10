import type { Health } from "../types";

interface Props {
  health: Health | null;
  error: string | null;
  checking: boolean;
  onRefresh: () => void;
}

const providerNames: Record<string, string> = { openai: "OpenAI", azure: "Azure OpenAI", mock: "Demo (mock)" };

export function HealthBar({ health, error, checking, onRefresh }: Props) {
  const vision = health?.vision;
  const blender = health?.blender;
  const visionTone = !vision ? "unknown" : !vision.configured ? "bad" : vision.provider === "mock" ? "warn" : "good";
  const blenderTone = !blender ? "unknown" : !blender.reachable ? "bad" : blender.busy ? "warn" : "good";
  const blenderLabel = !blender ? "checking\u2026" : !blender.reachable ? "offline" : blender.busy ? "busy" : "connected";

  return (
    <div className="health" aria-live="polite">
      {error && <span className="chip bad">Backend: {error}</span>}
      <span className={`chip ${visionTone}`} title={vision?.message}>
        Vision LLM: {vision ? (vision.provider ? providerNames[vision.provider] ?? vision.provider : "not configured") : "checking\u2026"}
        {vision && vision.provider && !vision.configured ? " (incomplete)" : ""}
      </span>
      <span className={`chip ${blenderTone}`} title={blender?.message}>
        Blender {blender ? `@ ${blender.address}` : ""}: {blenderLabel}
      </span>
      <button type="button" className="ghost" onClick={onRefresh} disabled={checking}>
        {checking ? "Checking\u2026" : "Recheck"}
      </button>
    </div>
  );
}
