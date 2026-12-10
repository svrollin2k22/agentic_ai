import type { Job, StageName, StageStatus } from "../types";

const STAGES: { name: StageName; title: string }[] = [
  { name: "vision", title: "Photo \u2192 schematic (vision LLM)" },
  { name: "drawing", title: "Schematic \u2192 technical drawing" },
  { name: "blender", title: "Schematic \u2192 3D model (Blender)" },
];

const ICONS: Record<StageStatus, string> = {
  pending: "\u25cb",
  running: "",
  done: "\u2713",
  error: "\u2715",
  unavailable: "!",
  skipped: "\u2013",
};

const LABELS: Record<StageStatus, string> = {
  pending: "Waiting",
  running: "Running",
  done: "Done",
  error: "Failed",
  unavailable: "Unavailable",
  skipped: "Skipped",
};

function duration(start: number | null, end: number | null): string | null {
  if (!start || !end) return null;
  const seconds = end - start;
  return seconds < 1 ? "<1 s" : `${seconds.toFixed(1)} s`;
}

export function StageList({ job }: { job: Job }) {
  return (
    <section className="card">
      <h2>2. Pipeline</h2>
      <ol className="stages">
        {STAGES.map(({ name, title }) => {
          const stage = job.stages[name];
          const took = duration(stage.started_at, stage.finished_at);
          return (
            <li key={name} className={`stage ${stage.status}`}>
              <span className="stage-icon" aria-hidden="true">
                {stage.status === "running" ? <span className="spinner" /> : ICONS[stage.status]}
              </span>
              <div>
                <div className="stage-title">
                  {title}
                  <span className="stage-status">
                    {LABELS[stage.status]}
                    {took ? ` \u00b7 ${took}` : ""}
                  </span>
                </div>
                {stage.message && <p className="stage-message">{stage.message}</p>}
              </div>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
