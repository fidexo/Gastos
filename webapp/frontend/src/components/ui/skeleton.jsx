import { cn } from "@/lib/utils"

function Skeleton({
  className,
  ...props
}) {
  return (
    <div
      data-slot="skeleton"
      className={cn("skeleton-shimmer relative overflow-hidden rounded-md bg-muted", className)}
      {...props} />
  );
}

export { Skeleton }
