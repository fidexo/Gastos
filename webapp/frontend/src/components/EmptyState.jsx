import { Sparkles } from "lucide-react";

export function EmptyState({ icon: Icon = Sparkles, title, description, action = null }) {
  return (
    <div role="status" className="text-center py-10 text-muted-foreground">
      <div className="w-12 h-12 rounded-2xl bg-muted flex items-center justify-center mx-auto mb-3">
        <Icon className="h-5 w-5 opacity-60" />
      </div>
      <div className="text-sm font-semibold text-foreground">{title}</div>
      {description && <div className="text-sm mt-1">{description}</div>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}
