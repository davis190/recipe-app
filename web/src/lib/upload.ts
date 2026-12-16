import { api } from "./api";
import type { UploadSlot } from "./types";

const MAX_EDGE = 2000;

/** Photos are re-encoded in the browser: smaller uploads, and HEIC (iPhone) becomes JPEG where the browser can decode it. */
async function prepare(file: File): Promise<File> {
  if (!file.type.startsWith("image/") || file.type === "image/gif") return file;
  if (file.size < 1_500_000 && ["image/jpeg", "image/png", "image/webp"].includes(file.type)) return file;
  try {
    const bmp = await createImageBitmap(file);
    const k = Math.min(1, MAX_EDGE / Math.max(bmp.width, bmp.height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(bmp.width * k);
    canvas.height = Math.round(bmp.height * k);
    canvas.getContext("2d")!.drawImage(bmp, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise<Blob | null>((ok) => canvas.toBlob(ok, "image/jpeg", 0.86));
    return blob ? new File([blob], file.name.replace(/\.\w+$/, "") + ".jpg", { type: "image/jpeg" }) : file;
  } catch {
    return file; // the server rejects types it can't read, with a clear message
  }
}

function post(slot: UploadSlot, file: File, onProgress: (sent: number) => void): Promise<void> {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    Object.entries(slot.fields).forEach(([k, v]) => form.append(k, v));
    form.append("file", file);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", slot.url);
    xhr.upload.onprogress = (e) => onProgress(e.loaded);
    xhr.onload = () => (xhr.status < 300 ? resolve() : reject(new Error("Upload failed. Try again.")));
    xhr.onerror = () => reject(new Error("Upload failed. Check your connection."));
    xhr.send(form);
  });
}

/** Upload files straight to S3; returns their keys for POST /imports. */
export async function uploadFiles(files: File[], onProgress: (pct: number) => void): Promise<string[]> {
  const ready = await Promise.all(files.map(prepare));
  const { uploads } = await api<{ uploads: UploadSlot[] }>("/uploads", {
    method: "POST",
    body: JSON.stringify({ files: ready.map((f) => ({ name: f.name, type: f.type || "application/octet-stream", size: f.size })) }),
  });
  const total = ready.reduce((n, f) => n + f.size, 0);
  const sent = ready.map(() => 0);
  await Promise.all(uploads.map((slot, i) => post(slot, ready[i], (n) => { sent[i] = n; onProgress(Math.round((100 * sent.reduce((a, b) => a + b, 0)) / total)); })));
  return uploads.map((u) => u.key);
}
