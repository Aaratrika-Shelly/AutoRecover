import { Activity, AlertTriangle } from "lucide-react";

import { DashboardShell } from "@/components/layout/DashboardShell";
import { DashboardSlotPlaceholder } from "@/components/placeholders/DashboardSlotPlaceholder";
import { SimulationControlsPanel } from "@/components/simulation/SimulationControlsPanel";
import { ServiceTopologyPanel } from "@/components/topology/ServiceTopologyPanel";

export default function HomePage() {
  return (
    <DashboardShell>
      <div className="space-y-6">
        <SimulationControlsPanel />

        <ServiceTopologyPanel />

        <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
          <DashboardSlotPlaceholder
            id="incidents"
            title="Incident List & Recovery Timeline"
            description="Recent incidents, blast-radius inspection, recovery decisions, and post-recovery verification stages."
            taskLabel="Frontend Task 3 (#21)"
            icon={<AlertTriangle size={16} className="text-amber-400" />}
            minHeightClass="min-h-[300px]"
          />

          <DashboardSlotPlaceholder
            id="metrics"
            title="Workload & Recovery Metrics"
            description="Recharts workload telemetry and baseline-versus-AutoRecover performance comparisons."
            taskLabel="Frontend Task 3 (#21)"
            icon={<Activity size={16} className="text-emerald-400" />}
            minHeightClass="min-h-[300px]"
          />
        </div>
      </div>
    </DashboardShell>
  );
}
