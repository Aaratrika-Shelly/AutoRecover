"use client";

import { useState, type FormEvent } from "react";
import { AlertTriangle, Loader2, Play, Square, Zap } from "lucide-react";

import { useSimulation } from "@/hooks/useSimulation";
import { ControlPlaneApiError } from "@/lib/api-client";
import {
  canStartSimulation,
  canStopSimulation,
  formatSimulationBadgeTone,
  validateSimulationConfig,
} from "@/lib/simulation-utils";
import type {
  EvaluationMode,
  FaultType,
  InventoryTarget,
  StartSimulationRequest,
} from "@/types/control-plane";

function extractErrorMessage(err: unknown): string {
  if (err instanceof ControlPlaneApiError) {
    return `${err.code}: ${err.message}`;
  }
  if (err instanceof Error) {
    return err.message;
  }
  return "Unexpected simulation control error.";
}

export function SimulationControlsPanel() {
  const { statusQuery, startMutation, stopMutation } = useSimulation();

  const [mode, setMode] = useState<EvaluationMode>("AUTORECOVER");
  const [requestsPerSecond, setRequestsPerSecond] = useState<number>(40);
  const [durationSeconds, setDurationSeconds] = useState<number>(60);
  const [faultType, setFaultType] = useState<FaultType>("LATENCY");
  const [targetService, setTargetService] = useState<InventoryTarget>("inventory-a");
  const [validationError, setValidationError] = useState<string | null>(null);

  const simulation = statusQuery.data;
  const currentStatus = simulation?.status ?? "IDLE";
  const currentRunId = simulation?.run_id || null;

  const startAllowed = canStartSimulation({
    status: currentStatus,
    isStarting: startMutation.isPending,
    isStopping: stopMutation.isPending,
  });
  const stopAllowed = canStopSimulation({
    status: currentStatus,
    runId: currentRunId,
    isStarting: startMutation.isPending,
    isStopping: stopMutation.isPending,
  });

  function handleStart(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!startAllowed) {
      return;
    }

    const payload: StartSimulationRequest = {
      mode,
      requests_per_second: Number(requestsPerSecond),
      duration_seconds: Number(durationSeconds),
      fault_type: faultType,
      target_service: targetService,
    };

    const validation = validateSimulationConfig(payload);
    if (validation) {
      setValidationError(validation);
      return;
    }

    setValidationError(null);
    startMutation.mutate(payload);
  }

  function handleStop() {
    if (!stopAllowed || !currentRunId) {
      return;
    }
    setValidationError(null);
    stopMutation.mutate({ run_id: currentRunId });
  }

  const activeError =
    validationError ??
    (startMutation.error
      ? extractErrorMessage(startMutation.error)
      : stopMutation.error
        ? extractErrorMessage(stopMutation.error)
        : statusQuery.error
          ? extractErrorMessage(statusQuery.error)
          : null);

  return (
    <section id="overview" className="panel">
      <div className="panel-heading">
        <div>
          <h2 className="flex items-center gap-2">
            <Zap size={16} className="text-blue-400" />
            Flash-Sale Simulation Controls
          </h2>
          <p className="muted mt-1 text-xs">
            Initiate or stop controlled traffic bursts and fault scenarios via the Control-Plane API.
          </p>
        </div>

        <span
          className={`inline-flex items-center gap-2 rounded-full border px-3 py-1 text-xs font-medium ${formatSimulationBadgeTone(
            currentStatus,
          )}`}
          data-testid="simulation-status-badge"
        >
          ● {statusQuery.isLoading ? "LOADING" : currentStatus}
        </span>
      </div>

      <div className="space-y-4 p-5">
        {activeError ? (
          <div
            role="alert"
            className="flex items-start gap-2.5 rounded-lg border border-red-800/70 bg-red-950/40 px-3.5 py-2.5 text-xs text-red-200"
          >
            <AlertTriangle size={15} className="mt-0.5 shrink-0 text-red-400" />
            <span>{activeError}</span>
          </div>
        ) : null}

        <form onSubmit={handleStart} className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <label className="flex flex-col gap-1.5 text-xs">
            <span className="muted font-medium">Execution Mode</span>
            <select
              aria-label="Execution Mode"
              value={mode}
              onChange={(e) => setMode(e.target.value as EvaluationMode)}
              disabled={!startAllowed}
              className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-blue-500 focus:outline-none disabled:opacity-60"
            >
              <option value="AUTORECOVER">AUTORECOVER</option>
              <option value="BASELINE">BASELINE</option>
            </select>
          </label>

          <label className="flex flex-col gap-1.5 text-xs">
            <span className="muted font-medium">Traffic Rate (req/sec)</span>
            <input
              aria-label="Traffic Rate (req/sec)"
              type="number"
              min={1}
              max={500}
              value={requestsPerSecond}
              onChange={(e) => setRequestsPerSecond(Number(e.target.value))}
              disabled={!startAllowed}
              className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-blue-500 focus:outline-none disabled:opacity-60"
            />
          </label>

          <label className="flex flex-col gap-1.5 text-xs">
            <span className="muted font-medium">Duration (seconds)</span>
            <input
              aria-label="Duration (seconds)"
              type="number"
              min={5}
              max={1800}
              value={durationSeconds}
              onChange={(e) => setDurationSeconds(Number(e.target.value))}
              disabled={!startAllowed}
              className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-blue-500 focus:outline-none disabled:opacity-60"
            />
          </label>

          <label className="flex flex-col gap-1.5 text-xs">
            <span className="muted font-medium">Fault Scenario</span>
            <select
              aria-label="Fault Scenario"
              value={faultType}
              onChange={(e) => setFaultType(e.target.value as FaultType)}
              disabled={!startAllowed}
              className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-blue-500 focus:outline-none disabled:opacity-60"
            >
              <option value="LATENCY">LATENCY</option>
              <option value="ERROR_RATE">ERROR_RATE</option>
              <option value="UNAVAILABLE">UNAVAILABLE</option>
            </select>
          </label>

          <label className="flex flex-col gap-1.5 text-xs">
            <span className="muted font-medium">Target Service</span>
            <select
              aria-label="Target Service"
              value={targetService}
              onChange={(e) => setTargetService(e.target.value as InventoryTarget)}
              disabled={!startAllowed}
              className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-blue-500 focus:outline-none disabled:opacity-60"
            >
              <option value="inventory-a">inventory-a</option>
              <option value="inventory-b">inventory-b</option>
            </select>
          </label>

          <div className="flex flex-wrap items-center gap-3 pt-1 sm:col-span-2 lg:col-span-5">
            <button
              type="submit"
              disabled={!startAllowed}
              className="action-button cursor-pointer"
            >
              {startMutation.isPending ? (
                <Loader2 size={15} className="animate-spin" />
              ) : (
                <Play size={15} />
              )}
              {startMutation.isPending ? "Starting Simulation..." : "Start Simulation"}
            </button>

            <button
              type="button"
              onClick={handleStop}
              disabled={!stopAllowed}
              className="action-button secondary cursor-pointer"
            >
              {stopMutation.isPending ? (
                <Loader2 size={15} className="animate-spin" />
              ) : (
                <Square size={14} />
              )}
              {stopMutation.isPending ? "Stopping..." : "Stop Simulation"}
            </button>

            <div className="muted text-xs">
              {currentRunId ? (
                <span>
                  Run ID: <code className="text-slate-200">{currentRunId}</code> ·{" "}
                  {simulation?.message}
                </span>
              ) : (
                <span>{simulation?.message ?? "Ready to initiate a simulation run."}</span>
              )}
            </div>
          </div>
        </form>
      </div>
    </section>
  );
}
