import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import { HealthBar } from "./components/HealthBar";
import { ModelPanel } from "./components/ModelPanel";
import { SchematicPanel } from "./components/SchematicPanel";
import { StageList } from "./components/StageList";
import { UploadPanel } from "./components/UploadPanel";
import type { Health, Job } from "./types";

const POLL_MS = 1000;

const errorText = (error: unknown) => (error instanceof Error ? error.message : String(error));

function EmptyState() {
  return (
    <section className="card empty">
      <h2>How it works</h2>
      <ol className="how">
        <li>
          <strong>Photo → schematic.</strong> A vision LLM (OpenAI or Azure OpenAI) describes the part as structured
          JSON: dimensions plus solid and cut features.
        </li>
        <li>
          <strong>Schematic → technical drawing.</strong> Front, top and right views with hidden lines, centerlines
          and dimensions.
        </li>
        <li>
          <strong>Schematic → 3D model.</strong> Blender builds the part through its MCP add-on (Blender Lab's MCP
          extension or MCP for Blender) and exports a GLB, shown here in an interactive Three.js viewer.
        </li>
      </ol>
    </section>
  );
}

export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);
  const [job, setJob] = useState<Job | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refreshHealth = useCallback(async () => {
    setChecking(true);
    try {
      setHealth(await api.health());
      setHealthError(null);
    } catch (err) {
      setHealthError(errorText(err));
    } finally {
      setChecking(false);
    }
  }, []);

  useEffect(() => {
    void refreshHealth();
  }, [refreshHealth]);

  const jobId = job?.id;
  const finished = job?.finished ?? true;

  useEffect(() => {
    if (!jobId || finished) return;
    let cancelled = false;
    let timer = 0;
    const tick = async () => {
      try {
        const next = await api.job(jobId);
        if (!cancelled) setJob(next);
      } catch (err) {
        if (!cancelled) setError(errorText(err));
      }
      if (!cancelled) timer = window.setTimeout(tick, POLL_MS);
    };
    timer = window.setTimeout(tick, POLL_MS / 2);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [jobId, finished]);

  // Blender's state may have changed while the job ran (e.g. it was started for a retry).
  useEffect(() => {
    if (jobId && finished) void refreshHealth();
  }, [jobId, finished, refreshHealth]);

  async function submit(file: File) {
    setSubmitting(true);
    setError(null);
    try {
      setJob(await api.createJob(file));
    } catch (err) {
      setError(errorText(err));
    } finally {
      setSubmitting(false);
    }
  }

  async function retry() {
    if (!job) return;
    setRetrying(true);
    setError(null);
    try {
      setJob(await api.retryBlender(job.id));
    } catch (err) {
      setError(errorText(err));
    } finally {
      setRetrying(false);
    }
  }

  const busy = submitting || (job !== null && !job.finished);

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <img src="/favicon.svg" alt="" width={36} height={36} />
          <div>
            <h1>Image → Schematic → Blender → Three.js</h1>
            <p>Photo of a mechanical part in; technical drawing and 3D model out.</p>
          </div>
        </div>
        <HealthBar health={health} error={healthError} checking={checking} onRefresh={() => void refreshHealth()} />
      </header>

      {health && !health.vision.configured && <div className="banner warn">{health.vision.message}</div>}
      {error && (
        <div className="banner bad" role="alert">
          {error}
        </div>
      )}

      <main className="layout">
        <aside className="sidebar">
          <UploadPanel maxUploadMb={health?.max_upload_mb ?? 10} busy={busy} onSubmit={(file) => void submit(file)} />
          {job && <StageList job={job} />}
          {job?.artifacts.image && (
            <section className="card">
              <h2>Source photo</h2>
              <img className="source" src={job.artifacts.image} alt={`Uploaded photo ${job.image_name}`} />
            </section>
          )}
        </aside>
        <div className="results">
          {job ? (
            <>
              <ModelPanel job={job} health={health} retrying={retrying} onRetry={() => void retry()} />
              <SchematicPanel job={job} />
            </>
          ) : (
            <EmptyState />
          )}
        </div>
      </main>
    </div>
  );
}
