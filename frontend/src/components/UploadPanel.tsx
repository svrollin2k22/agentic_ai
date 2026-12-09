import { useEffect, useState, type DragEvent } from "react";

interface Props {
  maxUploadMb: number;
  busy: boolean;
  onSubmit: (file: File) => void;
}

const ACCEPTED = ["image/png", "image/jpeg", "image/webp"];

export function UploadPanel({ maxUploadMb, busy, onSubmit }: Props) {
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);

  useEffect(() => {
    if (!file) return setPreview(null);
    const url = URL.createObjectURL(file);
    setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);

  function choose(candidate: File | undefined) {
    if (!candidate) return;
    if (!ACCEPTED.includes(candidate.type)) {
      setProblem("Choose a PNG, JPEG or WebP image.");
      return;
    }
    if (candidate.size > maxUploadMb * 1024 * 1024) {
      setProblem(`The image is larger than ${maxUploadMb} MB.`);
      return;
    }
    setProblem(null);
    setFile(candidate);
  }

  function onDrop(event: DragEvent<HTMLLabelElement>) {
    event.preventDefault();
    setDragging(false);
    choose(event.dataTransfer.files?.[0]);
  }

  return (
    <section className="card">
      <h2>1. Upload a photo</h2>
      <p className="muted">A clear photo of a single mechanical part, ideally with a known-size object for scale.</p>
      <label
        className={`dropzone${dragging ? " dragging" : ""}`}
        onDragOver={(event) => {
          event.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
      >
        <input
          className="visually-hidden"
          type="file"
          accept={ACCEPTED.join(",")}
          onChange={(event) => choose(event.target.files?.[0])}
        />
        {preview ? (
          <img src={preview} alt="Selected part" className="preview" />
        ) : (
          <span>
            <strong>Drop an image here</strong> or click to browse
            <br />
            <span className="muted">PNG, JPEG or WebP, up to {maxUploadMb} MB</span>
          </span>
        )}
      </label>
      {file && <p className="muted filename">{file.name}</p>}
      {problem && <p className="inline-error">{problem}</p>}
      <button type="button" className="primary" disabled={!file || busy} onClick={() => file && onSubmit(file)}>
        {busy ? "Working\u2026" : "Generate schematic & 3D model"}
      </button>
    </section>
  );
}
