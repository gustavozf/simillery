import { forceCollide, forceLink, forceManyBody, forceSimulation, forceX, forceY, SimulationNodeDatum } from "d3-force";
import { LayoutGrid, Network, RefreshCw } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api, Cluster, thumbUrl } from "../api";
import { fmtCount, go, scoreKind, useApp } from "../store";
import { Mosaic } from "./GalleriesPage";

type Data = Awaited<ReturnType<typeof api.clusters>>;
let kept: { key: string; data: Data } | null = null; // shown at once when coming back to this page

export function ClustersPage() {
  const app = useApp();
  const [view, setView] = useState<"grid" | "map">("grid");
  const kind = scoreKind(app.query);
  const minScore = kind && app.minScore(kind);
  const key = JSON.stringify([app.query, minScore, app.dataVersion, app.settings.cluster_min_similarity, app.settings.cluster_min_size]);
  const [data, setData] = useState<Data | null>(kept?.key === key ? kept.data : null);
  const [gran, setGran] = useState<string>(app.settings.cluster_granularity ?? "normal");
  const building = !!app.status?.jobs.some((j) => j.kind === "clusters" && j.status === "running");

  const job = app.status?.jobs.find((j) => j.kind === "clusters");
  const lastBuild = job && `${job.id} ${job.status}`; // changes even when a build ends between two looks at the status

  useEffect(() => {
    const ctrl = new AbortController();
    api
      .clusters({ ...app.query, ...(minScore !== null ? { min_score: minScore } : {}) }, ctrl.signal)
      .then((d) => {
        kept = { key, data: d };
        setData(d);
      })
      .catch(() => {});
    return () => ctrl.abort();
  }, [key, lastBuild]); // eslint-disable-line react-hooks/exhaustive-deps
  const [minSim, setMinSim] = useState<number>(app.settings.cluster_min_similarity ?? 0);
  const saveSetting = (patch: Record<string, unknown>) => api.saveSettings(patch).then(app.setSettings);

  const rebuild = () => api.rebuildClusters(gran).then(app.refreshStatus);

  return (
    <section className="page">
      <header className="page-head">
        <div>
          <h1>Clusters</h1>
          <p className="muted">
            {!data ? "Loading…" : `${fmtCount(data.clusters.length)} groups of similar items${data.filtered ? " matching your search" : ""}`}
          </p>
        </div>
        <div className="head-tools">
          <div className="seg" role="tablist" aria-label="Cluster view">
            <button role="tab" aria-selected={view === "grid"} className={view === "grid" ? "on" : ""} onClick={() => setView("grid")}>
              <LayoutGrid size={14} /> Grid
            </button>
            <button role="tab" aria-selected={view === "map"} className={view === "map" ? "on" : ""} onClick={() => setView("map")}>
              <Network size={14} /> Map
            </button>
          </div>
          <label className="threshold" title="Leave out items less similar than this to their cluster's centre">
            <span className="small muted">Min. similarity</span>
            <input
              type="range"
              min={0}
              max={0.95}
              step={0.05}
              value={minSim}
              onChange={(e) => setMinSim(Number(e.target.value))}
              onPointerUp={() => saveSetting({ cluster_min_similarity: minSim })}
              onKeyUp={() => saveSetting({ cluster_min_similarity: minSim })}
              aria-label="Minimum similarity within a cluster"
            />
            <span className="small">{minSim.toFixed(2)}</span>
          </label>
          <label className="threshold" title="Hide clusters with fewer items than this">
            <span className="small muted">Min. size</span>
            <input
              className="input num"
              type="number"
              min={1}
              defaultValue={app.settings.cluster_min_size ?? 1}
              onBlur={(e) => saveSetting({ cluster_min_size: Math.max(1, Number(e.target.value) || 1) })}
              aria-label="Minimum cluster size"
            />
          </label>
          <select className="input" value={gran} onChange={(e) => setGran(e.target.value)} aria-label="Cluster granularity" title="How finely to split the library">
            <option value="coarse">Coarse</option>
            <option value="normal">Normal</option>
            <option value="fine">Fine</option>
          </select>
          <button className="btn primary" onClick={rebuild} disabled={building}>
            <RefreshCw size={14} className={building ? "spin" : ""} /> {building ? "Building…" : data?.built ? "Rebuild" : "Build clusters"}
          </button>
        </div>
      </header>

      {data && !data.built ? (
        <div className="empty">
          <strong>No clusters yet.</strong>
          <p>Clusters group visually similar items across your whole library. Build them once indexing has finished; rebuild after big changes.</p>
        </div>
      ) : data && data.clusters.length === 0 ? (
        <div className="empty">
          <strong>No clusters match.</strong>
          <p>Clear some filters or change the search.</p>
        </div>
      ) : view === "grid" ? (
        <div className="grid-scroll">
          <div className="card-grid">
            {data?.clusters.map((c) => (
              <a key={c.id} href={`#/cluster/${c.id}`} className="card">
                <Mosaic ids={c.cover_ids} blur={app.blur} />
                <div className="card-text">
                  <strong>{fmtCount(c.count)} items</strong>
                  {c.count !== c.size && <span className="muted small">of {fmtCount(c.size)} in this cluster</span>}
                </div>
              </a>
            ))}
          </div>
        </div>
      ) : (
        data && <ClusterMap data={data} blur={app.blur} />
      )}
    </section>
  );
}

type Node = SimulationNodeDatum & { c: Cluster; r: number; img?: HTMLImageElement | HTMLCanvasElement };

/** A few pixels of the picture, drawn large later: blurred in every browser (Safari has no canvas filters). */
function smeared(img: HTMLImageElement): HTMLCanvasElement {
  const c = document.createElement("canvas");
  c.width = 6;
  c.height = Math.max(1, Math.round((6 * img.height) / img.width));
  c.getContext("2d")!.drawImage(img, 0, 0, c.width, c.height);
  return c;
}

function ClusterMap({ data, blur }: { data: Data; blur: boolean }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
  const view = useRef({ x: 0, y: 0, k: 1 });
  const nodesRef = useRef<Node[]>([]);
  const [hover, setHover] = useState<{ n: Node; x: number; y: number } | null>(null);
  const draw = useRef<() => void>(() => {});

  useEffect(() => {
    const canvas = canvasRef.current!;
    const wrap = wrapRef.current!;
    const ctx = canvas.getContext("2d")!;
    const max = Math.max(...data.clusters.map((c) => c.count), 1);
    const spread = Math.max(300, Math.sqrt(data.clusters.length) * 90);
    const nodes: Node[] = data.clusters.map((c) => ({ c, r: 14 + 46 * Math.sqrt(c.count / max), x: c.x * spread, y: c.y * spread }));
    const byId = new Map(nodes.map((n) => [n.c.id, n]));
    const links = data.edges.filter((e) => byId.has(e.a) && byId.has(e.b)).map((e) => ({ source: byId.get(e.a)!, target: byId.get(e.b)!, sim: e.sim }));
    nodesRef.current = nodes;

    for (const n of nodes) {
      if (!n.c.cover_ids[0]) continue;
      const img = new Image();
      img.onload = () => {
        n.img = blur ? smeared(img) : img;
        draw.current();
      };
      img.src = thumbUrl(n.c.cover_ids[0]);
    }

    const resize = () => {
      const dpr = window.devicePixelRatio || 1;
      canvas.width = wrap.clientWidth * dpr;
      canvas.height = wrap.clientHeight * dpr;
      canvas.style.width = `${wrap.clientWidth}px`;
      canvas.style.height = `${wrap.clientHeight}px`;
      draw.current();
    };

    draw.current = () => {
      const dpr = window.devicePixelRatio || 1;
      const { x, y, k } = view.current;
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      ctx.setTransform(dpr * k, 0, 0, dpr * k, dpr * (canvas.width / dpr / 2 + x), dpr * (canvas.height / dpr / 2 + y));
      ctx.strokeStyle = "rgba(255,255,255,0.12)";
      ctx.lineWidth = 1 / k;
      for (const l of links) {
        ctx.beginPath();
        ctx.moveTo(l.source.x!, l.source.y!);
        ctx.lineTo(l.target.x!, l.target.y!);
        ctx.stroke();
      }
      for (const n of nodes) {
        ctx.save();
        ctx.beginPath();
        ctx.arc(n.x!, n.y!, n.r, 0, Math.PI * 2);
        ctx.closePath();
        ctx.fillStyle = "#1e2128";
        ctx.fill();
        ctx.clip();
        if (n.img?.width) {
          const s = Math.max((n.r * 2) / n.img.width, (n.r * 2) / n.img.height);
          const w = n.img.width * s;
          const h = n.img.height * s;
          ctx.drawImage(n.img, n.x! - w / 2, n.y! - h / 2, w, h);
        }
        ctx.restore();
      }
      for (const n of nodes) {
        ctx.beginPath();
        ctx.arc(n.x!, n.y!, n.r, 0, Math.PI * 2);
        ctx.strokeStyle = hoverId.current === n.c.id ? "#f5b544" : "rgba(255,255,255,0.25)";
        ctx.lineWidth = (hoverId.current === n.c.id ? 3 : 1.5) / k;
        ctx.stroke();
        if (n.r * k > 22) {
          const label = n.c.count.toLocaleString();
          ctx.font = `${11 / k}px system-ui, sans-serif`;
          const tw = ctx.measureText(label).width;
          ctx.fillStyle = "rgba(14,15,18,0.8)";
          ctx.fillRect(n.x! - tw / 2 - 4 / k, n.y! + n.r - 16 / k, tw + 8 / k, 14 / k);
          ctx.fillStyle = "#e8e9ec";
          ctx.textAlign = "center";
          ctx.fillText(label, n.x!, n.y! + n.r - 5 / k);
        }
      }
    };

    const sim = forceSimulation(nodes)
      .force("charge", forceManyBody().strength(-30))
      .force("link", forceLink(links).distance((l: any) => 40 + (1 - l.sim) * 200).strength(0.2))
      .force("collide", forceCollide<Node>((n) => n.r + 4))
      .force("x", forceX(0).strength(0.02))
      .force("y", forceY(0).strength(0.02))
      .alphaDecay(0.04)
      .on("tick", () => draw.current());

    const ro = new ResizeObserver(resize);
    ro.observe(wrap);
    resize();
    return () => {
      sim.stop();
      ro.disconnect();
    };
  }, [data, blur]);

  const hoverId = useRef<number | null>(null);
  const toWorld = (cx: number, cy: number) => {
    const rect = canvasRef.current!.getBoundingClientRect();
    const { x, y, k } = view.current;
    return [(cx - rect.left - rect.width / 2 - x) / k, (cy - rect.top - rect.height / 2 - y) / k];
  };
  const hit = (cx: number, cy: number) => {
    const [wx, wy] = toWorld(cx, cy);
    return nodesRef.current.find((n) => (n.x! - wx) ** 2 + (n.y! - wy) ** 2 <= n.r ** 2) ?? null;
  };

  const drag = useRef<{ x: number; y: number; moved: boolean } | null>(null);
  return (
    <div className="map-wrap" ref={wrapRef}>
      <canvas
        ref={canvasRef}
        aria-label="Cluster map. Click a circle to open its items."
        onWheel={(e) => {
          const v = view.current;
          const rect = canvasRef.current!.getBoundingClientRect();
          const mx = e.clientX - rect.left - rect.width / 2;
          const my = e.clientY - rect.top - rect.height / 2;
          const nk = Math.min(6, Math.max(0.1, v.k * Math.exp(-e.deltaY * 0.0015)));
          v.x = mx - ((mx - v.x) * nk) / v.k;
          v.y = my - ((my - v.y) * nk) / v.k;
          v.k = nk;
          draw.current();
        }}
        onMouseDown={(e) => (drag.current = { x: e.clientX, y: e.clientY, moved: false })}
        onMouseMove={(e) => {
          if (drag.current) {
            const dx = e.clientX - drag.current.x;
            const dy = e.clientY - drag.current.y;
            if (Math.abs(dx) + Math.abs(dy) > 2) drag.current.moved = true;
            view.current.x += dx;
            view.current.y += dy;
            drag.current.x = e.clientX;
            drag.current.y = e.clientY;
            draw.current();
            return;
          }
          const n = hit(e.clientX, e.clientY);
          if ((n?.c.id ?? null) !== hoverId.current) {
            hoverId.current = n?.c.id ?? null;
            draw.current();
          }
          const rect = canvasRef.current!.getBoundingClientRect();
          setHover(n ? { n, x: e.clientX - rect.left, y: e.clientY - rect.top } : null);
        }}
        onMouseUp={(e) => {
          const d = drag.current;
          drag.current = null;
          if (d && !d.moved) {
            const n = hit(e.clientX, e.clientY);
            if (n) go(`#/cluster/${n.c.id}`);
          }
        }}
        onMouseLeave={() => {
          drag.current = null;
          setHover(null);
        }}
        style={{ cursor: hover ? "pointer" : "grab" }}
      />
      {hover && (
        <div className="map-tip" style={{ left: hover.x + 14, top: hover.y + 14 }}>
          <strong>{hover.n.c.count.toLocaleString()} items</strong>
          <span className="muted small">Click to open</span>
        </div>
      )}
      <div className="map-legend">
        <span>Circle size: number of items</span>
        <span>Lines: clusters that look alike</span>
        <span>Scroll to zoom · drag to pan</span>
      </div>
    </div>
  );
}
