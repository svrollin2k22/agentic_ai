import type { Health, Job } from "../types";
import { ModelViewer } from "./ModelViewer";

interface Props {
  job: Job;
  health: Health | null;
  retrying: boolean;
  onRetry: () => void;
}

function SetupSteps({ address }: { address: string }) {
  return (
    <>
      <p>Enable <strong>one</strong> of these MCP add-ons in Blender (both listen on port 9876 by default):</p>
      <ul className="setup">
        <li>
          <strong>Blender Lab "MCP" extension</strong> (Blender 5.1+,{" "}
          <a href="https://www.blender.org/lab/mcp-server/" target="_blank" rel="noreferrer">
            blender.org/lab/mcp-server
          </a>
          ): enable it under <em>Edit → Preferences → Add-ons</em>.
        </li>
        <li>
          <strong>MCP for Blender</strong> (
          <a href="https://github.com/ahujasid/blender-mcp" target="_blank" rel="noreferrer">
            ahujasid/blender-mcp
          </a>
          ): enable it, then in the 3D Viewport press <kbd>N</kbd>, open the <em>MCP for Blender</em> tab and click{" "}
          <strong>Connect to MCP server</strong>.
        </li>
      </ul>
      <p>
        The app expects the add-on on <code>{address}</code>. Then click <strong>Retry 3D build</strong>.
      </p>
    </>
  );
}

export function ModelPanel({ job, health, retrying, onRetry }: Props) {
  const stage = job.stages.blender;
  const model = job.artifacts.model;
  const stats = job.blender;
  const canRetry = job.finished && !!job.artifacts.schematic;
  const address = health?.blender.address ?? "127.0.0.1:9876";

  let body;
  if (model && stage.status === "done") {
    body = <ModelViewer url={model} />;
  } else if (stage.status === "pending" || stage.status === "running") {
    body = (
      <div className="placeholder">
        <span className="spinner" /> {stage.status === "running" ? "Building the model in Blender…" : stage.message ?? "Waiting for the schematic…"}
      </div>
    );
  } else if (stage.status === "skipped") {
    body = <div className="placeholder">{stage.message}</div>;
  } else {
    body = (
      <div className={`notice ${stage.status === "unavailable" ? "warn" : "bad"}`} role="alert">
        <h3>{stage.status === "unavailable" ? "Blender is not reachable" : "The Blender build failed"}</h3>
        <p>{stage.message}</p>
        {stage.detail && (
          <details>
            <summary>Blender traceback</summary>
            <pre>{stage.detail}</pre>
          </details>
        )}
        {stage.status === "unavailable" && <SetupSteps address={address} />}
        <p className="muted">The schematic and technical drawing are still available.</p>
      </div>
    );
  }

  return (
    <section className="card">
      <div className="card-head">
        <h2>3D model</h2>
        <div className="actions">
          {model && stage.status === "done" && (
            <a className="button ghost" href={model} download={`${job.id}.glb`}>
              Download GLB
            </a>
          )}
          {canRetry && stage.status !== "done" && (
            <button type="button" className="primary" onClick={onRetry} disabled={retrying}>
              {retrying ? "Retrying…" : "Retry 3D build"}
            </button>
          )}
          {canRetry && stage.status === "done" && (
            <button type="button" className="ghost" onClick={onRetry} disabled={retrying}>
              Rebuild
            </button>
          )}
        </div>
      </div>
      {body}
      {stats && stage.status === "done" && (
        <p className="muted stats">
          {stats.blender_version ? `Blender ${stats.blender_version} · ` : ""}
          {stats.vertices?.toLocaleString()} vertices · {stats.faces?.toLocaleString()} faces
          {stats.dimensions_m ? ` · ${stats.dimensions_m.map((v) => (v * 1000).toFixed(1)).join(" × ")} mm` : ""}
        </p>
      )}
    </section>
  );
}
