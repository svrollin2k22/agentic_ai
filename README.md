# Image → Schematic → Blender → Three.js

Upload a photo of a mechanical part and get back:

1. **A schematic.** A vision LLM (OpenAI or Azure OpenAI) describes the part as structured JSON: overall dimensions plus solid and cut features.
2. **A technical drawing.** An SVG with front, top and right views (third-angle projection), hidden lines, centerlines, dimensions and a title block.
3. **A 3D model.** A running Blender builds the part through an MCP add-on and exports a GLB. Two add-ons are supported: Blender Lab's official [MCP extension](https://www.blender.org/lab/mcp-server/) and the community [MCP for Blender](https://github.com/ahujasid/blender-mcp) add-on.
4. **An interactive viewer.** The web app shows the GLB in Three.js, next to the drawing and the schematic details.

```
photo ──► FastAPI backend ──► vision LLM ──► PartSchematic (JSON)
                                                │
                       ┌────────────────────────┴────────────────────────┐
                       ▼                                                 ▼
            SVG technical drawing                    bpy script ──► Blender (MCP add-on socket)
                                                                         │  GLB
                                                                         ▼
                                     React + Three.js UI ◄── /api/jobs/{id}/model.glb
```

## Repository layout

| Path | What it is |
|---|---|
| `backend/app/schema.py` | The `PartSchematic` contract (Pydantic). It is compatible with OpenAI *strict* structured outputs. |
| `backend/app/vision.py` | Stage 1: photo → schematic (OpenAI, Azure OpenAI or the `mock` demo provider) |
| `backend/app/drawing.py` | Stage 2: schematic → SVG technical drawing |
| `backend/app/blender_script.py` | Stage 3a: schematic → self-contained `bpy` script (builds, exports and returns the GLB) |
| `backend/app/blender_client.py` | Stage 3b: TCP client for the Blender MCP add-ons. It speaks both protocols and auto-detects which one is listening. |
| `backend/app/pipeline.py`, `jobs.py`, `main.py` | Background jobs, file-backed job store and the FastAPI routes |
| `backend/tests/` | pytest suite. It includes a fake add-on server and an optional test that runs in real Blender. |
| `frontend/` | React + TypeScript + Vite + Three.js web app |

## Prerequisites

- Python 3.11+ and Node.js 20+.
- Blender with an MCP add-on: either the Blender Lab **MCP** extension (Blender 5.1+) or **MCP for Blender** (Blender 3.0+). Developed against Blender 5.3.
- An OpenAI API key or an Azure OpenAI deployment of a vision model that supports structured outputs. Without one, you can run with `VISION_PROVIDER=mock` (see [Demo mode](#demo-mode)).

## Quick start

```powershell
# 1. Configuration
Copy-Item .env.example .env      # then edit .env (macOS/Linux: cp .env.example .env)

# 2. Backend (http://127.0.0.1:8000)
cd backend
python -m venv .venv
.venv\Scripts\activate           # macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
uvicorn app.main:app --reload

# 3. Frontend dev server (http://localhost:5173, proxies /api to the backend)
cd frontend
npm install
npm run dev
```

**Single-server option:** run `npm run build` in `frontend/`. The backend then serves the built UI at http://127.0.0.1:8000.

### Blender and an MCP add-on

Install Blender (blender.org or the Microsoft Store), start it, and enable **one** of these add-ons. Both listen on `127.0.0.1:9876` by default. If both are enabled, they compete for the port and builds stall, so keep only one enabled and restart Blender after switching.

**Option A: Blender Lab "MCP" extension** (official, Blender 5.1+, [blender.org/lab/mcp-server](https://www.blender.org/lab/mcp-server/))

1. Install the extension.
2. Enable it under **Edit → Preferences → Add-ons**. Its server starts with the add-on.

**Option B: MCP for Blender** ([ahujasid/blender-mcp](https://github.com/ahujasid/blender-mcp), Blender 3.0+)

1. Download `addon.py`, or run `uvx mcp-for-blender install-addon`.
2. Install it via **Edit → Preferences → Add-ons → Install from Disk…** (the ▾ menu, top right) and enable **MCP for Blender**.
3. In the 3D Viewport, press **N**, open the **MCP for Blender** tab and click **Connect to MCP server**.

How the app uses the add-on:

- It talks to the add-on's socket directly, using the same protocol the add-on's own MCP server uses. You don't need to run an MCP host.
- `BLENDER_MCP_PROTOCOL=auto` (the default) detects which add-on is listening. The `/api/health` endpoint and the header show which one it found.
- An AI assistant connected through the add-on's MCP server can use the same Blender at the same time.
- Each build replaces the contents of an `ImageTo3D` collection in the open scene, so the part also stays visible in Blender.
- If you change an add-on's port, set `BLENDER_MCP_PORT` to match.

### Demo mode

Set `VISION_PROVIDER=mock` to skip the LLM. Every upload then returns a bundled sample (a flanged bushing with a keyed bore and four bolt holes). The drawing and Blender stages still run for real, so you can try the UI and your Blender setup without API keys.

## Configuration

Settings come from environment variables or a `.env` file in the repo root or `backend/`. See `.env.example`.

| Variable | Default | Purpose |
|---|---|---|
| `VISION_PROVIDER` | `auto` | `auto`, `openai`, `azure` or `mock`. `auto` picks Azure if `AZURE_OPENAI_ENDPOINT` and `AZURE_OPENAI_API_KEY` are set, otherwise OpenAI if `OPENAI_API_KEY` is set. |
| `OPENAI_API_KEY`, `OPENAI_MODEL`, `OPENAI_BASE_URL` | –, `gpt-4o`, – | OpenAI settings |
| `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_DEPLOYMENT`, `AZURE_OPENAI_API_VERSION` | –, –, –, `2024-10-21` | Azure OpenAI settings. The deployment name is used as the model. |
| `VISION_TIMEOUT_SECONDS` | `120` | LLM request timeout |
| `BLENDER_MCP_HOST`, `BLENDER_MCP_PORT` | `127.0.0.1`, `9876` | Add-on socket address |
| `BLENDER_MCP_PROTOCOL` | `auto` | `auto`, `blender-lab` (Blender Lab MCP extension) or `blender-mcp` (MCP for Blender) |
| `BLENDER_CONNECT_TIMEOUT_SECONDS`, `BLENDER_TIMEOUT_SECONDS` | `3`, `180` | Connect and build timeouts |
| `MAX_UPLOAD_MB` | `10` | Upload limit. Only PNG, JPEG and WebP are accepted, detected by file content. |
| `DATA_DIR` | `backend/data` | Job storage: upload, `schematic.json`, `drawing.svg`, `model.glb` |
| `FRONTEND_DIST` | `frontend/dist` | Built UI served by the backend |
| `HTTPS_PROXY` / `NO_PROXY` | – | Honored by the OpenAI SDK when you're behind a proxy |

## When something is missing

Each stage reports its own status (`done`, `error`, `unavailable` or `skipped`) with a message you can act on. Results from earlier stages stay available.

| Situation | What you see |
|---|---|
| No LLM credentials | The vision stage fails with the exact environment variables to set (or a pointer to `VISION_PROVIDER=mock`). The drawing and Blender stages are skipped. |
| LLM unreachable, bad key or wrong model/deployment | A specific message, e.g. "check `HTTPS_PROXY`", "HTTP 401", "404 for deployment …" |
| The model returns an invalid schematic | A validation summary, e.g. `features.2.diameter: must be greater than 0` |
| Blender not running, or add-on not connected | Blender is marked **Unavailable**, with setup steps and a **Retry 3D build** button. The drawing is still shown. |
| Blender accepts connections but doesn't respond (dialog open, add-on stalled, or two MCP add-ons competing for port 9876) | Reported within about 15 s as **Unavailable**, with instructions to close the dialog or keep only one add-on enabled |
| The Blender script fails | An error with Blender's traceback (expandable in the UI) |

The header also shows live status for the LLM and Blender (`GET /api/health`).

## API

| Method & path | Description |
|---|---|
| `GET /api/health` | LLM configuration and Blender reachability (`reachable`, `busy`) |
| `POST /api/jobs` | Multipart `image` upload. Returns `202` with the job; the pipeline runs in the background. |
| `GET /api/jobs/{id}` | Job status: per-stage `status` and `message`, artifact URLs, the schematic and Blender stats |
| `GET /api/jobs/{id}/image` · `/schematic` · `/drawing.svg` · `/model.glb` | Artifacts |
| `POST /api/jobs/{id}/retry-blender` | Re-runs only the Blender stage, e.g. after you start Blender |

## The schematic format

The model is axis-aligned constructive solid geometry: `part = union(add features) − union(subtract features)`.

- Units are `mm` or `in`.
- Z is up. The origin is at the center of the part's footprint, with the bottom face at `z = 0`.
- X is length, Y is width and Z is height.
- Features are `box` (size), `cylinder` (diameter, height, axis), `cone` (bottom and top diameter, height, axis) or `sphere` (diameter). Each one has `center`, `operation` (`add` or `subtract`), `id` and `label`.
- The schematic also includes `overall` dimensions, an `edge_finish` (none, fillet or chamfer), `callouts`, `assumptions` and a `confidence` score.
- See `backend/app/samples/flanged_bushing.json` for a full example.

## Tests

```powershell
cd backend
pytest                      # unit + API tests; uses a fake add-on server, no Blender or API key needed
```

The test marked `blender` runs the generated script inside real Blender, using the [`bpy`](https://pypi.org/project/bpy/) module (Blender as a Python package). It's skipped when `bpy` isn't installed. `bpy` wheels only exist for the Python version that Blender bundles (for example, `bpy` 5.3 needs Python 3.13). To run it:

```powershell
pip install bpy
pytest -m blender
```

For the frontend, `npm run build` typechecks (`tsc`) and bundles the app.

## Security notes

- LLM output is only ever *data*. It's validated by Pydantic and embedded in the Blender script as a JSON string literal. No LLM-authored code is executed.
- Both add-ons run arbitrary Python sent to their socket inside Blender, so keep them bound to localhost.
- Don't expose this backend to untrusted networks without adding authentication.
- Uploads are size-limited and type-checked by file content. The SVG is served with a restrictive `Content-Security-Policy`.

## Limitations

- Only axis-aligned primitives are supported: no rotations, threads, sweeps or freeform surfaces. Organic objects are approximated.
- Dimensions are estimates from a single photo. Including an object of known size in the photo improves them.
- Hidden-line classification in the drawing uses bounding boxes, so complex overlapping cuts may be drawn conservatively.
