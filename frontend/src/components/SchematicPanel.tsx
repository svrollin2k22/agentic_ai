import type { Feature, Job, PartSchematic } from "../types";

const n = (value: number) => Number(value.toFixed(2)).toString();

function featureSize(feature: Feature): string {
  switch (feature.shape) {
    case "box":
      return `${n(feature.size.x)} \u00d7 ${n(feature.size.y)} \u00d7 ${n(feature.size.z)}`;
    case "cylinder":
      return `\u00d8${n(feature.diameter)} \u00d7 ${n(feature.height)} along ${feature.axis.toUpperCase()}`;
    case "cone":
      return `\u00d8${n(feature.bottom_diameter)}\u2192\u00d8${n(feature.top_diameter)} \u00d7 ${n(feature.height)} along ${feature.axis.toUpperCase()}`;
    case "sphere":
      return `\u00d8${n(feature.diameter)}`;
  }
}

function SchematicDetails({ schematic }: { schematic: PartSchematic }) {
  const { overall, units } = schematic;
  const confidence = Math.round(schematic.confidence * 100);
  return (
    <div className="details">
      <div className="details-head">
        <div>
          <h3>{schematic.name}</h3>
          <p className="muted">{schematic.description}</p>
        </div>
        <dl className="facts">
          <dt>Material</dt>
          <dd>{schematic.material}</dd>
          <dt>Envelope</dt>
          <dd>
            {n(overall.length)} × {n(overall.width)} × {n(overall.height)} {units}
          </dd>
          <dt>Edges</dt>
          <dd>{schematic.edge_finish.type === "none" ? "sharp" : `${schematic.edge_finish.type} ${n(schematic.edge_finish.size)} ${units}`}</dd>
          <dt>Confidence</dt>
          <dd>
            <meter min={0} max={100} low={40} high={75} optimum={100} value={confidence} /> {confidence}%
          </dd>
        </dl>
      </div>

      <h4>Features ({schematic.features.length})</h4>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th scope="col">Feature</th>
              <th scope="col">Operation</th>
              <th scope="col">Shape</th>
              <th scope="col">Size ({units})</th>
              <th scope="col">Center (x, y, z)</th>
            </tr>
          </thead>
          <tbody>
            {schematic.features.map((feature) => (
              <tr key={feature.id}>
                <td>{feature.label}</td>
                <td className={feature.operation === "add" ? "op-add" : "op-cut"}>
                  {feature.operation === "add" ? "+ add" : "\u2212 cut"}
                </td>
                <td>{feature.shape}</td>
                <td>{featureSize(feature)}</td>
                <td>
                  {n(feature.center.x)}, {n(feature.center.y)}, {n(feature.center.z)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {schematic.callouts.length > 0 && (
        <>
          <h4>Key dimensions</h4>
          <ul className="callouts">
            {schematic.callouts.map((callout, index) => (
              <li key={index}>
                <span>{callout.label}</span>
                <strong>
                  {callout.kind === "diameter" ? "\u00d8" : callout.kind === "radius" ? "R" : ""}
                  {n(callout.value)}
                  {callout.kind === "angle" ? "\u00b0" : ` ${units}`}
                </strong>
              </li>
            ))}
          </ul>
        </>
      )}

      {schematic.assumptions.length > 0 && (
        <>
          <h4>Assumptions</h4>
          <ul className="assumptions">
            {schematic.assumptions.map((assumption, index) => (
              <li key={index}>{assumption}</li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

export function SchematicPanel({ job }: { job: Job }) {
  const { drawing, schematic: schematicUrl } = job.artifacts;
  const stage = job.stages.drawing;
  return (
    <section className="card">
      <div className="card-head">
        <h2>Technical drawing</h2>
        <div className="actions">
          {drawing && (
            <a className="button ghost" href={drawing} download={`${job.id}-drawing.svg`}>
              Download SVG
            </a>
          )}
          {schematicUrl && (
            <a className="button ghost" href={schematicUrl} download={`${job.id}-schematic.json`}>
              Download JSON
            </a>
          )}
        </div>
      </div>
      {drawing ? (
        <a href={drawing} target="_blank" rel="noreferrer" title="Open full size">
          <img className="drawing" src={drawing} alt="Technical drawing with front, top and right views" />
        </a>
      ) : (
        <div className="placeholder">
          {stage.status === "pending" || stage.status === "running" ? (
            <>
              <span className="spinner" /> Waiting for the schematic…
            </>
          ) : (
            stage.message ?? "No drawing."
          )}
        </div>
      )}
      {job.schematic && <SchematicDetails schematic={job.schematic} />}
    </section>
  );
}
