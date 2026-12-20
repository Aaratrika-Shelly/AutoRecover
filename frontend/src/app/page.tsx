"use client";

import { useMemo, useState } from "react";
import { Activity, AlertTriangle, CheckCircle2, Clock3, Play, RefreshCw, ShieldCheck, Zap } from "lucide-react";
import { ReactFlow, Background, Controls, MiniMap, type Node, type Edge } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { Area, AreaChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

const baseNodes: Node[] = [
  { id: "order-service", position: { x: 300, y: 20 }, data: { label: "Order Service" }, style: { background: "#172554", color: "#dbeafe", border: "1px solid #3b82f6", borderRadius: 12, padding: 14, width: 170 } },
  { id: "inventory-router", position: { x: 300, y: 150 }, data: { label: "Inventory Router" }, style: { background: "#1e293b", color: "#e2e8f0", border: "1px solid #64748b", borderRadius: 12, padding: 14, width: 170 } },
  { id: "inventory-a", position: { x: 60, y: 290 }, data: { label: "Inventory A · Degraded" }, style: { background: "#451a1a", color: "#fecaca", border: "1px solid #ef4444", borderRadius: 12, padding: 14, width: 190 } },
  { id: "inventory-b", position: { x: 540, y: 290 }, data: { label: "Inventory B · Healthy" }, style: { background: "#052e2b", color: "#a7f3d0", border: "1px solid #10b981", borderRadius: 12, padding: 14, width: 190 } },
  { id: "recovery-api", position: { x: 60, y: 450 }, data: { label: "Recovery API" }, style: { background: "#312e81", color: "#ddd6fe", border: "1px solid #818cf8", borderRadius: 12, padding: 14, width: 170 } },
  { id: "recovery-worker", position: { x: 540, y: 450 }, data: { label: "Recovery Worker" }, style: { background: "#312e81", color: "#ddd6fe", border: "1px solid #818cf8", borderRadius: 12, padding: 14, width: 170 } },
];

const baseEdges: Edge[] = [
  { id: "e1", source: "order-service", target: "inventory-router", animated: true },
  { id: "e2", source: "inventory-router", target: "inventory-a", label: "primary", style: { stroke: "#ef4444" } },
  { id: "e3", source: "inventory-router", target: "inventory-b", label: "failover", style: { stroke: "#10b981" } },
  { id: "e4", source: "recovery-api", target: "inventory-router", style: { stroke: "#818cf8", strokeDasharray: "5 5" } },
  { id: "e5", source: "recovery-worker", target: "inventory-b", style: { stroke: "#818cf8", strokeDasharray: "5 5" } },
];

const chartData = [
  { time: "14:00", baseline: 96, autorecover: 96 },
  { time: "14:05", baseline: 91, autorecover: 96 },
  { time: "14:10", baseline: 62, autorecover: 94 },
  { time: "14:15", baseline: 48, autorecover: 97 },
  { time: "14:20", baseline: 70, autorecover: 98 },
  { time: "14:25", baseline: 88, autorecover: 98 },
  { time: "14:30", baseline: 94, autorecover: 99 },
];

const incidents = [
  ["INC-2048", "Inventory A health check failed", "Automatic failover initiated", "14:21:08"],
  ["INC-2047", "Elevated checkout latency", "Inventory dependency degradation", "14:18:42"],
  ["INC-2046", "Retry threshold exceeded", "Recovery worker started diagnosis", "14:12:16"],
];

export default function Dashboard() {
  const [running, setRunning] = useState(false);
  const [recovered, setRecovered] = useState(false);
  const [activity, setActivity] = useState("System initialized · demo environment");

  const nodes = useMemo(() => baseNodes.map(n => {
    if (n.id === "inventory-a" && recovered) return { ...n, data: { label: "Inventory A · Standby" }, style: { ...n.style, background: "#1e293b", color: "#cbd5e1", border: "1px solid #64748b" } };
    if (n.id === "inventory-b" && recovered) return { ...n, data: { label: "Inventory B · Active" }, style: { ...n.style, boxShadow: "0 0 18px #10b98144" } };
    return n;
  }), [recovered]);

  const edges = useMemo(() => baseEdges.map(e => e.id === "e2" && recovered
    ? { ...e, style: { stroke: "#64748b" } }
    : e.id === "e3" && recovered ? { ...e, animated: true, style: { stroke: "#10b981", strokeWidth: 3 } } : e), [recovered]);

  function start() {
    setRunning(true);
    setRecovered(false);
    setActivity("Flash-sale simulation started · demo mode");
  }

  function failover() {
    setRecovered(true);
    setRunning(false);
    setActivity("Failover completed · traffic routed to Inventory B · demo mode");
  }

  function reset() {
    setRunning(false);
    setRecovered(false);
    setActivity("Demo state reset");
  }

  return (
    <main className="min-h-screen p-5 md:p-8">
      <div className="mx-auto max-w-[1450px]">
        <header className="mb-7 flex flex-wrap items-center justify-between gap-5">
          <div>
            <div className="flex items-center gap-2 text-sm text-blue-400"><ShieldCheck size={17}/> AUTORECOVER CONTROL PLANE</div>
            <h1 className="mt-2 text-3xl font-semibold">Resilience Dashboard</h1>
            <p className="muted mt-1 text-sm">Service health, incident response and automated recovery.</p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="demo-pill">● DEMO ENVIRONMENT</span>
            <button className="action-button" onClick={start} disabled={running}><Play size={15}/> Start simulation</button>
            <button className="action-button secondary" onClick={failover}><Zap size={15}/> Trigger failover</button>
            <button className="icon-button" onClick={reset} title="Reset"><RefreshCw size={16}/></button>
          </div>
        </header>

        <div className="mb-5 rounded-xl border border-slate-800 bg-slate-900/60 px-4 py-3 text-sm">
          <span className="muted">Latest activity: </span>{activity}
          <span className="ml-3 text-xs text-amber-400">Illustrative demo data · not live backend data</span>
        </div>

        <section className="mb-6 grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {[
            ["Service availability", recovered ? "99.98%" : "98.42%", Activity],
            ["Mean time to recover", recovered ? "18s" : "42s", Clock3],
            ["Active incidents", recovered ? "0" : running ? "2" : "1", AlertTriangle],
            ["Recovery success rate", "98.7%", CheckCircle2],
          ].map(([label, value, Icon]: any) => (
            <div className="panel p-5" key={label}>
              <div className="flex items-center justify-between"><span className="muted text-sm">{label}</span><Icon size={18} className="text-blue-400"/></div>
              <div className="mt-3 text-2xl font-semibold">{value}</div>
              <div className="mt-2 text-xs text-emerald-400">↑ Demo evaluation metric</div>
            </div>
          ))}
        </section>

        <section className="mb-6 grid grid-cols-1 gap-5 xl:grid-cols-[1.5fr_1fr]">
          <div className="panel overflow-hidden">
            <div className="panel-heading"><div><h2>Service topology</h2><p className="muted mt-1 text-xs">Six services · fixed dependency layout</p></div><span className="status">● {recovered ? "All operational" : "1 degraded"}</span></div>
            <div className="h-[530px]">
              <ReactFlow nodes={nodes} edges={edges} fitView nodesDraggable={false} nodesConnectable={false} elementsSelectable={false}>
                <Background color="#334155" gap={22}/><Controls/><MiniMap/>
              </ReactFlow>
            </div>
          </div>

          <div className="flex flex-col gap-5">
            <div className="panel">
              <div className="panel-heading"><div><h2>Recovery operations</h2><p className="muted mt-1 text-xs">Operator controls · demo mode</p></div><Zap size={18}/></div>
              <div className="space-y-3 p-5">
                <div className="rounded-lg border border-slate-800 p-4"><div className="flex justify-between text-sm"><b>Flash-sale workload</b><span className="text-emerald-400">{running ? "RUNNING" : "IDLE"}</span></div><p className="muted mt-1 text-xs">40 requests/sec · simulated workload</p><button className="action-button mt-3 w-full" onClick={start} disabled={running}><Play size={14}/> Start workload</button></div>
                <div className="rounded-lg border border-slate-800 p-4"><div className="flex justify-between text-sm"><b>Inventory failover</b><span className="text-emerald-400">{recovered ? "SUCCEEDED" : "READY"}</span></div><p className="muted mt-1 text-xs">Route traffic from Inventory A to B</p><button className="action-button secondary mt-3 w-full" onClick={failover} disabled={recovered}><Zap size={14}/> Execute failover</button></div>
                <button className="w-full rounded-lg border border-slate-700 p-2 text-sm" onClick={reset}><RefreshCw size={14} className="mr-2 inline"/>Reset demo state</button>
              </div>
            </div>
            <div className="panel">
              <div className="panel-heading"><h2>System status</h2><span className="text-xs text-emerald-400">Operational</span></div>
              <div className="space-y-4 p-5">
                {["Order Service", "Inventory Router", "Inventory A", "Inventory B", "Recovery API", "Recovery Worker"].map(name => (
                  <div className="flex justify-between text-sm" key={name}><span>{name}</span><span className={name === "Inventory A" && !recovered ? "text-red-400" : "text-emerald-400"}>{name === "Inventory A" && !recovered ? "Degraded" : name === "Inventory A" ? "Standby" : "Healthy"}</span></div>
                ))}
              </div>
            </div>
          </div>
        </section>

        <section className="mb-6 grid grid-cols-1 gap-5 xl:grid-cols-2">
          <div className="panel">
            <div className="panel-heading"><div><h2>Availability trend</h2><p className="muted mt-1 text-xs">Baseline vs AutoRecover · sample data</p></div></div>
            <div className="h-[270px] p-4"><ResponsiveContainer width="100%" height="100%"><LineChart data={chartData}><CartesianGrid stroke="#1e293b" strokeDasharray="3 3"/><XAxis dataKey="time" stroke="#64748b"/><YAxis domain={[0,100]} stroke="#64748b"/><Tooltip/><Legend/><Line dataKey="baseline" stroke="#f59e0b" name="Baseline" strokeWidth={2}/><Line dataKey="autorecover" stroke="#34d399" name="AutoRecover" strokeWidth={2}/></LineChart></ResponsiveContainer></div>
          </div>
          <div className="panel">
            <div className="panel-heading"><div><h2>Checkout success rate</h2><p className="muted mt-1 text-xs">Simulated workload evaluation</p></div></div>
            <div className="h-[270px] p-4"><ResponsiveContainer width="100%" height="100%"><AreaChart data={chartData}><CartesianGrid stroke="#1e293b" strokeDasharray="3 3"/><XAxis dataKey="time" stroke="#64748b"/><YAxis domain={[0,100]} stroke="#64748b"/><Tooltip/><Area dataKey="autorecover" name="Success rate %" stroke="#38bdf8" fill="#0c4a6e" strokeWidth={2}/></AreaChart></ResponsiveContainer></div>
          </div>
        </section>

        <section className="panel mb-8">
          <div className="panel-heading"><div><h2>Incident timeline</h2><p className="muted mt-1 text-xs">Recent detection and recovery events · sample records</p></div><span className="text-xs text-emerald-400">Recovery pipeline ready</span></div>
          <div className="divide-y divide-slate-800">
            {incidents.map(([id, title, detail, time]) => <div className="flex flex-wrap items-center gap-3 px-5 py-4" key={id}><AlertTriangle size={18} className="text-amber-400"/><div className="min-w-0 flex-1"><div className="text-sm font-medium">{title}</div><div className="muted mt-1 text-xs">{id} · {detail}</div></div><span className="muted text-xs">{time}</span><span className="rounded-full border border-emerald-900 px-3 py-1 text-xs text-emerald-400">RECOVERED</span></div>)}
          </div>
        </section>
        <footer className="pb-4 text-center text-xs text-slate-600">AutoRecover · Frontend MVP · Demo data only</footer>
      </div>
    </main>
  );
}
