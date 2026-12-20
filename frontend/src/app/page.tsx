import { IncidentTimelinePanel } from "@/components/incidents/IncidentTimelinePanel";
import { DashboardShell } from "@/components/layout/DashboardShell";
import { MetricsVisualizationPanel } from "@/components/metrics/MetricsVisualizationPanel";
import { SimulationControlsPanel } from "@/components/simulation/SimulationControlsPanel";
import { ServiceTopologyPanel } from "@/components/topology/ServiceTopologyPanel";

export default function HomePage() {
  return (
    <DashboardShell>
      <div className="space-y-6">
        <SimulationControlsPanel />

        <ServiceTopologyPanel />

        <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
          <IncidentTimelinePanel />

          <MetricsVisualizationPanel />
        </div>
      </div>
    </DashboardShell>
  );
}
