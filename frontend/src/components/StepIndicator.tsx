import { Check } from "lucide-react";

interface StepIndicatorProps {
  currentStep: number;
  maxReachedStep: number;
  onSelectStep: (step: number) => void;
}

const STEPS = [
  { id: 1, title: "TAZ GeoJSON" },
  { id: 2, title: "OD Excel / CSV" },
  { id: 3, title: "Context & Policy" },
  { id: 4, title: "Run Mapping" },
  { id: 5, title: "Results Dashboard" },
  { id: 6, title: "Export" },
];

export function StepIndicator({ currentStep, maxReachedStep, onSelectStep }: StepIndicatorProps) {
  return (
    <nav className="flex flex-wrap items-center gap-2 border-b border-slate-200 bg-white px-6 py-3">
      {STEPS.map((step, idx) => {
        const isActive = step.id === currentStep;
        const isCompleted = step.id < currentStep || (step.id <= maxReachedStep && step.id !== currentStep);
        const canClick = step.id <= maxReachedStep;

        return (
          <div key={step.id} className="flex items-center">
            <button
              type="button"
              disabled={!canClick}
              onClick={() => canClick && onSelectStep(step.id)}
              className={`flex items-center gap-2 rounded-full px-3 py-1.5 text-xs font-medium transition ${
                isActive
                  ? "bg-indigo-600 text-white shadow-sm"
                  : isCompleted
                  ? "bg-indigo-50 text-indigo-700 hover:bg-indigo-100"
                  : "bg-slate-100 text-slate-400 cursor-not-allowed"
              }`}
            >
              <span
                className={`flex h-5 w-5 items-center justify-center rounded-full text-[11px] font-semibold ${
                  isActive
                    ? "bg-white/20 text-white"
                    : isCompleted
                    ? "bg-indigo-600 text-white"
                    : "bg-slate-200 text-slate-500"
                }`}
              >
                {isCompleted && !isActive ? <Check className="h-3 w-3" /> : step.id}
              </span>
              {step.title}
            </button>
            {idx < STEPS.length - 1 && <div className="mx-1.5 h-px w-4 bg-slate-200" />}
          </div>
        );
      })}
    </nav>
  );
}
