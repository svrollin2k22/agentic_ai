// Mirrors backend/app/schema.py and the job payload from backend/app/jobs.py.

export type Axis = "x" | "y" | "z";
export type Vec3 = { x: number; y: number; z: number };

interface FeatureBase {
  id: string;
  label: string;
  operation: "add" | "subtract";
  center: Vec3;
}

export type Feature =
  | (FeatureBase & { shape: "box"; size: Vec3 })
  | (FeatureBase & { shape: "cylinder"; diameter: number; height: number; axis: Axis })
  | (FeatureBase & { shape: "cone"; bottom_diameter: number; top_diameter: number; height: number; axis: Axis })
  | (FeatureBase & { shape: "sphere"; diameter: number });

export interface Callout {
  label: string;
  kind: "linear" | "diameter" | "radius" | "angle";
  value: number;
  view: "front" | "top" | "right";
}

export interface PartSchematic {
  name: string;
  description: string;
  units: "mm" | "in";
  material: string;
  overall: { length: number; width: number; height: number };
  features: Feature[];
  edge_finish: { type: "none" | "fillet" | "chamfer"; size: number };
  callouts: Callout[];
  assumptions: string[];
  confidence: number;
}

export type StageName = "vision" | "drawing" | "blender";
export type StageStatus = "pending" | "running" | "done" | "error" | "unavailable" | "skipped";

export interface Stage {
  status: StageStatus;
  message: string | null;
  detail: string | null;
  started_at: number | null;
  finished_at: number | null;
}

export interface BlenderStats {
  object?: string;
  vertices?: number;
  faces?: number;
  dimensions_m?: number[];
  glb_bytes?: number;
  blender_version?: string;
}

export interface Job {
  id: string;
  created_at: number;
  image_name: string;
  provider: string | null;
  finished: boolean;
  revision: number;
  stages: Record<StageName, Stage>;
  artifacts: { image: string | null; schematic: string | null; drawing: string | null; model: string | null };
  schematic: PartSchematic | null;
  blender: BlenderStats | null;
}

export interface Health {
  vision: { provider: string | null; configured: boolean; message: string };
  blender: {
    address: string;
    protocol: "blender-lab" | "blender-mcp" | null;
    reachable: boolean;
    busy: boolean;
    message: string;
  };
  max_upload_mb: number;
}
