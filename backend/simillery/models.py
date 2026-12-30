"""Local AI models: CLIP embeddings (open_clip/torch) and faces (InsightFace ONNX via onnxruntime).

Everything runs on this machine. Weights are downloaded once into the data folder.
Set SG_FAKE_MODELS=1 to use tiny deterministic stand-ins (tests, UI work without weights).
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import logging
import os
import threading
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

log = logging.getLogger("simillery.models")
FAKE = os.environ.get("SG_FAKE_MODELS") == "1"
CLIP_DIM_FAKE = 512
FACE_DIM = 512
DET_BATCH, FACE_BATCH = 16, 64  # images per detector run, face crops per embedding run
BUFFALO_URL = "https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip"


# ---------------------------------------------------------------- hardware
def hardware() -> dict:
    """What the models will run on. 'gpu' false means show the slower-on-CPU notice."""
    if FAKE:
        return {"device": "cpu", "name": "fake models", "gpu": False, "face_providers": ["CPUExecutionProvider"]}
    info = {"device": "cpu", "name": "CPU", "gpu": False}
    try:
        import torch

        if torch.cuda.is_available():
            info = {"device": "cuda", "name": torch.cuda.get_device_name(0), "gpu": True}
        elif getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
            info = {"device": "mps", "name": "Apple Silicon GPU (Metal)", "gpu": True}
    except ImportError:
        info["name"] = "CPU (PyTorch not installed)"
    info["face_providers"] = _ort_providers()
    return info


def _ort_providers() -> list[str]:
    try:
        import onnxruntime as ort
        import torch
    except ImportError:
        return []
    if env := os.environ.get("SG_ORT_PROVIDERS"):
        return env.split(",")
    avail = ort.get_available_providers()
    if not torch.cuda.is_available():  # onnxruntime-gpu lists CUDA even on PCs without an NVIDIA card
        avail = [p for p in avail if p != "CUDAExecutionProvider"]
    # CoreML is skipped by default: SCRFD's dynamic shapes are unreliable there; CPU is fast enough on Apple Silicon.
    prefer = ["CUDAExecutionProvider", "DmlExecutionProvider", "CPUExecutionProvider"]
    return [p for p in prefer if p in avail] or ["CPUExecutionProvider"]


def _fake_vec(seed: bytes, dim: int) -> np.ndarray:
    rng = np.random.default_rng(int.from_bytes(hashlib.sha256(seed).digest()[:8], "little"))
    v = rng.standard_normal(dim).astype(np.float32)
    return v / np.linalg.norm(v)


_FAKE_PROJ = np.random.default_rng(7).standard_normal((192, CLIP_DIM_FAKE)).astype(np.float32)


def _remove_mac_shadow_files(*packages: str) -> None:
    """On drives that cannot store Mac file attributes (exFAT), macOS adds a hidden binary "._name" next to every file.
    These packages read every .py or .json in their folders and crash on those. Runs before each import, because
    installing or updating packages brings them back."""
    for name in packages:
        spec = importlib.util.find_spec(name)
        for folder in (spec and spec.submodule_search_locations) or ():
            for p in Path(folder).rglob("._*"):
                try:
                    with p.open("rb") as f:
                        shadow = f.read(4) == b"\x00\x05\x16\x07"  # AppleDouble; never delete anything else
                    if shadow:
                        p.unlink()
                except OSError as e:
                    log.warning("could not remove %s: %s", p, e)


# ---------------------------------------------------------------- CLIP
class Clip:
    def __init__(self, model_name: str, pretrained: str, cache_dir: Path):
        self.model_name, self.pretrained, self.cache_dir = model_name, pretrained, cache_dir
        self._lock = threading.Lock()
        self._model = None

    @property
    def dim(self) -> int:
        if FAKE:
            return CLIP_DIM_FAKE
        if not hasattr(self, "_dim"):
            self._dim = int(self.encode_text(["probe"]).shape[1])
        return self._dim

    def _load(self):
        if self._model is not None or FAKE:
            return
        with self._lock:
            if self._model is not None:
                return
            _remove_mac_shadow_files("transformers", "open_clip")
            import open_clip
            import torch

            self.device = hardware()["device"]
            log.info("loading CLIP %s/%s on %s", self.model_name, self.pretrained, self.device)
            model, _, preprocess = open_clip.create_model_and_transforms(
                self.model_name, pretrained=self.pretrained, device=self.device, cache_dir=str(self.cache_dir)
            )
            model.eval()
            self._torch = torch
            self._preprocess = preprocess
            self._tokenizer = open_clip.get_tokenizer(self.model_name, cache_dir=str(self.cache_dir))
            self._model = model

    def prepare(self, im: Image.Image):
        """The CPU part of encoding (resize, normalise), so callers can run it on several threads."""
        if FAKE:
            return im
        self._load()
        return self._preprocess(im)

    def encode_images(self, images: list) -> np.ndarray:
        """images: PIL images, or what prepare() returned for them."""
        if FAKE:
            out = []
            for im in images:
                small = np.asarray(im.convert("RGB").resize((8, 8)), dtype=np.float32).reshape(-1) / 255.0 - 0.5
                v = small @ _FAKE_PROJ
                out.append(v / (np.linalg.norm(v) + 1e-8))
            return np.stack(out).astype(np.float32)
        self._load()
        torch = self._torch
        batch = torch.stack([self._preprocess(im) if isinstance(im, Image.Image) else im for im in images]).to(self.device)
        with torch.no_grad():
            feats = self._model.encode_image(batch)
            feats = feats / feats.norm(dim=-1, keepdim=True)
        return feats.float().cpu().numpy()

    def encode_text(self, texts: list[str]) -> np.ndarray:
        if FAKE:
            return np.stack([_fake_vec(t.encode(), CLIP_DIM_FAKE) for t in texts])
        self._load()
        torch = self._torch
        tokens = self._tokenizer(texts).to(self.device)
        with torch.no_grad():
            feats = self._model.encode_text(tokens)
            feats = feats / feats.norm(dim=-1, keepdim=True)
        return feats.float().cpu().numpy()


# ---------------------------------------------------------------- faces
@dataclass
class Face:
    box: tuple[float, float, float, float]  # x1, y1, x2, y2 in pixels
    score: float
    kps: np.ndarray  # (5, 2)
    embedding: np.ndarray | None = None
    age: float | None = None
    gender: str | None = None


_ARCFACE_DST = np.array(
    [[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366], [41.5493, 92.3655], [70.7299, 92.2041]],
    dtype=np.float32,
)


class FaceAnalyzer:
    """SCRFD detector + ArcFace embedding + gender/age, from InsightFace's buffalo_l pack."""

    def __init__(self, models_dir: Path, det_thresh: float = 0.5, det_size: int = 640):
        self.dir = models_dir / "buffalo_l"
        self.det_thresh, self.det_size = det_thresh, det_size
        self._lock = threading.Lock()
        self._ready = False

    def _ensure_weights(self):
        needed = ["det_10g.onnx", "w600k_r50.onnx", "genderage.onnx"]
        if all((self.dir / n).exists() for n in needed):
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        log.info("downloading face models from %s", BUFFALO_URL)
        with urllib.request.urlopen(BUFFALO_URL, timeout=120) as r:
            data = r.read()
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for info in z.infolist():
                name = Path(info.filename).name
                if name in needed:
                    (self.dir / name).write_bytes(z.read(info))

    def _load(self):
        if self._ready or FAKE:
            return
        with self._lock:
            if self._ready:
                return
            import onnxruntime as ort

            self._ensure_weights()
            providers = _ort_providers()
            if "CUDAExecutionProvider" in providers:
                ort.preload_dlls()  # finds the CUDA libraries installed with PyTorch and onnxruntime-gpu
            opts = ort.SessionOptions()
            opts.log_severity_level = 3

            def sess(name, patch=lambda b: b):
                model = patch((self.dir / name).read_bytes())
                try:
                    return ort.InferenceSession(model, opts, providers=providers)
                except Exception:  # provider failed to initialise: fall back to CPU
                    log.warning("onnxruntime providers %s failed for %s, using CPU", providers, name)
                    return ort.InferenceSession(model, opts, providers=["CPUExecutionProvider"])

            self.det = sess("det_10g.onnx", _any_batch_size)
            self.rec = sess("w600k_r50.onnx")
            self.ga = sess("genderage.onnx")
            self._det_in = self.det.get_inputs()[0].name
            self._rec_in = self.rec.get_inputs()[0].name
            self._ga_in = self.ga.get_inputs()[0].name
            self._ready = True
            log.info("face models run on %s", self.running_on)
            if providers[0] != self.running_on:
                log.warning("face models could not use %s", providers[0])

    @property
    def running_on(self) -> str | None:
        """The provider the detector really got, or None until the models are loaded."""
        return self.det.get_providers()[0] if self._ready else None

    # -- detection (SCRFD decoding, 3 strides x 2 anchors with keypoints)
    def _detect(self, imgs: list[np.ndarray]) -> list[list[Face]]:
        import cv2

        size, n = self.det_size, len(imgs)
        blob = np.zeros((n, size, size, 3), dtype=np.uint8)
        scales = []
        for i, img in enumerate(imgs):
            h, w = img.shape[:2]
            scale = size / max(h, w)
            nh, nw = int(round(h * scale)), int(round(w * scale))
            blob[i, :nh, :nw] = cv2.resize(img, (nw, nh))
            scales.append(scale)
        blob = ((blob.astype(np.float32) - 127.5) / 128.0).transpose(0, 3, 1, 2)
        if n == 1 or isinstance(self.det.get_inputs()[0].shape[0], str) or self.det.get_inputs()[0].shape[0] is None:
            runs = [(self.det.run(None, {self._det_in: blob}), n)]
        else:  # a detector file we could not patch: one image at a time
            runs = [(self.det.run(None, {self._det_in: blob[i:i + 1]}), 1) for i in range(n)]
        outs = []  # per image: the 9 output maps
        for maps, m in runs:
            # the model puts the batch between the grid and the anchors: (rows, cols, batch, 2 anchors, values)
            grids = [size // s for s in (8, 16, 32)] * 3
            split = [o.reshape(g, g, m, 2, -1) for o, g in zip(maps, grids)]
            outs += [[o[:, :, i] for o in split] for i in range(m)]
        return [self._decode(o, scale) for o, scale in zip(outs, scales)]

    def _decode(self, outs: list[np.ndarray], scale: float) -> list[Face]:
        size, fmc = self.det_size, 3
        boxes, scores, kpss = [], [], []
        for idx, stride in enumerate((8, 16, 32)):
            sc = outs[idx].reshape(-1)
            bb = outs[idx + fmc].reshape(-1, 4) * stride
            kp = outs[idx + 2 * fmc].reshape(-1, 10) * stride
            fh = fw = size // stride
            centers = np.stack(np.mgrid[:fh, :fw][::-1], axis=-1).astype(np.float32).reshape(-1, 2) * stride
            centers = np.repeat(centers, 2, axis=0)
            keep = np.where(sc >= self.det_thresh)[0]
            if not len(keep):
                continue
            c = centers[keep]
            b = bb[keep]
            boxes.append(np.stack([c[:, 0] - b[:, 0], c[:, 1] - b[:, 1], c[:, 0] + b[:, 2], c[:, 1] + b[:, 3]], 1))
            k = kp[keep].reshape(-1, 5, 2) + c[:, None, :]
            kpss.append(k)
            scores.append(sc[keep])
        if not boxes:
            return []
        boxes = np.concatenate(boxes) / scale
        kpss = np.concatenate(kpss) / scale
        scores = np.concatenate(scores)
        keep = _nms(boxes, scores, 0.4)
        return [Face(tuple(map(float, boxes[i])), float(scores[i]), kpss[i]) for i in keep]

    def _embed(self, found: list[tuple[np.ndarray, Face]]):
        import cv2

        crops = []
        for img, f in found:
            M, _ = cv2.estimateAffinePartial2D(f.kps.astype(np.float32), _ARCFACE_DST, method=cv2.LMEDS)
            crops.append(cv2.warpAffine(img, M, (112, 112), borderValue=0.0))
        blob = ((np.stack(crops).astype(np.float32) - 127.5) / 127.5).transpose(0, 3, 1, 2)
        emb = self.rec.run(None, {self._rec_in: blob})[0]
        emb = emb / np.linalg.norm(emb, axis=1, keepdims=True)
        for (_, f), e in zip(found, emb):
            f.embedding = e.astype(np.float32)

    def _genderage(self, found: list[tuple[np.ndarray, Face]]):
        import cv2

        crops = []
        for img, f in found:
            x1, y1, x2, y2 = f.box
            cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
            s = 96.0 / (max(x2 - x1, y2 - y1) * 1.5)
            M = np.array([[s, 0, 48 - s * cx], [0, s, 48 - s * cy]], dtype=np.float32)
            crops.append(cv2.warpAffine(img, M, (96, 96), borderValue=0.0))
        blob = np.stack(crops).astype(np.float32).transpose(0, 3, 1, 2)  # mean/std are baked into this model
        preds = self.ga.run(None, {self._ga_in: blob})[0]
        for (_, f), p in zip(found, preds):
            f.gender = "male" if int(np.argmax(p[:2])) == 1 else "female"
            f.age = float(np.clip(p[2] * 100, 0, 100))

    def analyze(self, im: Image.Image) -> list[Face]:
        """Detect faces in an RGB image and fill embedding, age and gender."""
        return self.analyze_batch([im])[0]

    def analyze_batch(self, ims: list[Image.Image]) -> list[list[Face]]:
        """analyze() for many images, sent to the models in batches."""
        if FAKE or not ims:
            return [[] for _ in ims]
        self._load()
        out = []
        for i in range(0, len(ims), DET_BATCH):
            imgs = [np.ascontiguousarray(np.asarray(im.convert("RGB"))) for im in ims[i : i + DET_BATCH]]
            faces = [[f for f in fs if (f.box[2] - f.box[0]) >= 24] for fs in self._detect(imgs)]  # skip tiny faces
            found = [(img, f) for img, fs in zip(imgs, faces) for f in fs]
            for k in range(0, len(found), FACE_BATCH):  # a crowd photo must not become one huge batch
                self._embed(found[k : k + FACE_BATCH])
                self._genderage(found[k : k + FACE_BATCH])
            out += faces
        return out


def _any_batch_size(model: bytes) -> bytes:
    """InsightFace exported the detector for one image at a time, though its layers accept any number.

    Rewrites the first dimension of the input shape (1, 3, ?, ?) in the ONNX file from "1" to "unnamed, any size".
    Both spellings take four bytes, so nothing else in the file moves and no ONNX library is needed."""
    fixed, free = b"\x0a\x02\x08\x01\x0a\x02\x08\x03", b"\x0a\x02\x12\x00\x0a\x02\x08\x03"
    if model.count(fixed) != 1:
        log.warning("unexpected face detector file: detecting faces one image at a time")
        return model
    return model.replace(fixed, free)


def _nms(boxes: np.ndarray, scores: np.ndarray, thresh: float) -> list[int]:
    x1, y1, x2, y2 = boxes.T
    areas = (x2 - x1 + 1) * (y2 - y1 + 1)
    order = scores.argsort()[::-1]
    keep = []
    while order.size:
        i = order[0]
        keep.append(int(i))
        xx1 = np.maximum(x1[i], x1[order[1:]])
        yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]])
        yy2 = np.minimum(y2[i], y2[order[1:]])
        inter = np.maximum(0, xx2 - xx1 + 1) * np.maximum(0, yy2 - yy1 + 1)
        ovr = inter / (areas[i] + areas[order[1:]] - inter)
        order = order[np.where(ovr <= thresh)[0] + 1]
    return keep
