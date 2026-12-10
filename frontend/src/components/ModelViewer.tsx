import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

interface Props {
  url: string;
}

interface ViewerState {
  model?: THREE.Object3D;
  resetView?: () => void;
}

function setWireframe(root: THREE.Object3D, on: boolean) {
  root.traverse((child) => {
    const mesh = child as THREE.Mesh;
    if (!mesh.isMesh) return;
    const materials = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
    materials.forEach((material) => {
      (material as THREE.MeshStandardMaterial).wireframe = on;
    });
  });
}

export function ModelViewer({ url }: Props) {
  const mountRef = useRef<HTMLDivElement>(null);
  const stateRef = useRef<ViewerState>({});
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [error, setError] = useState<string | null>(null);
  const [wireframe, setWireframeState] = useState(false);

  useEffect(() => {
    const mount = mountRef.current;
    if (!mount) return;
    setStatus("loading");
    setError(null);

    const renderer = new THREE.WebGLRenderer({ antialias: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    mount.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0xeef2f6);
    const pmrem = new THREE.PMREMGenerator(renderer);
    const environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
    scene.environment = environment;
    scene.add(new THREE.HemisphereLight(0xffffff, 0x8899aa, 0.6));
    const sun = new THREE.DirectionalLight(0xffffff, 1.2);
    sun.position.set(2, 4, 3);
    scene.add(sun);

    const camera = new THREE.PerspectiveCamera(40, 1, 0.001, 1000);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;

    const resize = () => {
      const { clientWidth: width, clientHeight: height } = mount;
      if (!width || !height) return;
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
    };
    const observer = new ResizeObserver(resize);
    observer.observe(mount);
    resize();

    let grid: THREE.GridHelper | undefined;
    let disposed = false;
    new GLTFLoader().load(
      url,
      (gltf) => {
        if (disposed) return;
        const model = gltf.scene;
        const box = new THREE.Box3().setFromObject(model);
        const size = box.getSize(new THREE.Vector3());
        const center = box.getCenter(new THREE.Vector3());
        // Center the part on the origin and stand it on the grid.
        model.position.sub(center).add(new THREE.Vector3(0, size.y / 2, 0));
        scene.add(model);

        const maxDim = Math.max(size.x, size.y, size.z) || 1;
        grid = new THREE.GridHelper(maxDim * 4, 20, 0x9aa8b6, 0xcfd8e1);
        scene.add(grid);

        const resetView = () => {
          const distance = (maxDim / (2 * Math.tan((camera.fov * Math.PI) / 360))) * 1.7;
          camera.near = distance / 100;
          camera.far = distance * 100;
          camera.position.set(distance * 0.75, distance * 0.6, distance * 0.95);
          camera.updateProjectionMatrix();
          controls.target.set(0, size.y / 2, 0);
          controls.update();
        };
        resetView();
        stateRef.current = { model, resetView };
        setStatus("ready");
      },
      undefined,
      (err) => {
        if (disposed) return;
        setStatus("error");
        setError(err instanceof Error ? err.message : String(err));
      },
    );

    let frame = 0;
    const animate = () => {
      frame = requestAnimationFrame(animate);
      controls.update();
      renderer.render(scene, camera);
    };
    animate();

    return () => {
      disposed = true;
      cancelAnimationFrame(frame);
      observer.disconnect();
      controls.dispose();
      scene.traverse((child) => {
        const mesh = child as THREE.Mesh;
        if (mesh.geometry) mesh.geometry.dispose();
        const materials = mesh.material ? (Array.isArray(mesh.material) ? mesh.material : [mesh.material]) : [];
        materials.forEach((material) => material.dispose());
      });
      grid?.dispose();
      environment.dispose();
      pmrem.dispose();
      renderer.dispose();
      mount.removeChild(renderer.domElement);
      stateRef.current = {};
    };
  }, [url]);

  useEffect(() => {
    if (stateRef.current.model) setWireframe(stateRef.current.model, wireframe);
  }, [wireframe, status]);

  return (
    <div className="viewer-wrap">
      <div
        ref={mountRef}
        className="viewer"
        role="img"
        aria-label="Interactive 3D model; drag to orbit, scroll to zoom"
      />
      {status === "loading" && (
        <div className="viewer-overlay">
          <span className="spinner" /> Loading model…
        </div>
      )}
      {status === "error" && <div className="viewer-overlay inline-error">Could not load the model: {error}</div>}
      <div className="viewer-toolbar">
        <label className="toggle">
          <input type="checkbox" checked={wireframe} onChange={(event) => setWireframeState(event.target.checked)} />
          Wireframe
        </label>
        <button type="button" className="ghost" onClick={() => stateRef.current.resetView?.()} disabled={status !== "ready"}>
          Reset view
        </button>
      </div>
    </div>
  );
}
