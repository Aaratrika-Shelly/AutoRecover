import type { ReactNode } from "react";

interface DashboardSlotPlaceholderProps {
  id: string;
  title: string;
  description: string;
  taskLabel: string;
  icon?: ReactNode;
  minHeightClass?: string;
}

export function DashboardSlotPlaceholder({
  id,
  title,
  description,
  taskLabel,
  icon,
  minHeightClass = "min-h-[260px]",
}: DashboardSlotPlaceholderProps) {
  return (
    <section id={id} className="panel overflow-hidden">
      <div className="panel-heading">
        <div>
          <h2 className="flex items-center gap-2">
            {icon}
            {title}
          </h2>
          <p className="muted mt-1 text-xs">{description}</p>
        </div>
        <span className="status">{taskLabel}</span>
      </div>

      <div className={`flex flex-col items-center justify-center p-8 text-center ${minHeightClass}`}>
        <div className="max-w-md rounded-xl border border-dashed border-slate-700/90 bg-slate-900/40 px-6 py-5">
          <p className="text-sm font-medium text-slate-200">{title} Slot Ready</p>
          <p className="muted mt-1.5 text-xs leading-relaxed">
            Modular integration target for {taskLabel}. Shared API client, TypeScript contracts, and
            TanStack Query polling provider are configured.
          </p>
        </div>
      </div>
    </section>
  );
}
