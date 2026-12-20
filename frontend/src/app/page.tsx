import { Activity, AlertTriangle, Network } from "lucide-react";

import { DashboardShell } from "@/components/layout/DashboardShell";
import { DashboardSlotPlaceholder } from "@/components/placeholders/DashboardSlotPlaceholder";
import { SimulationControlsPanel } from "@/components/simulation/SimulationControlsPanel";

export default function HomePage() {
  return (
    <DashboardShell>
      <div className="space-y-6">
        <SimulationControlsPanel />

        <DashboardSlotPlaceholder
          id="topology"
          title="Service Dependency Topology"
          description="Interactive React Flow graph of workload services, active/inactive routing paths, and blast-radius highlighting."
          taskLabel="Frontend Task 2 (#20)"
          icon={<Network size={16} className="text-blue-400" />}
          minHeightClass="min-h-[360px]"
        />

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
