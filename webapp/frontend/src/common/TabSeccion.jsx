export function TabSeccion({ active, icon: Icon, label, color, colorBg, onClick }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-current={active ? "true" : undefined}
      className={`flex flex-col items-center justify-center gap-0.5 rounded-xl border py-2 px-1 text-[0.68rem] font-medium transition-colors active:scale-[0.97] ${
        active ? "border-transparent" : "border-border bg-card text-muted-foreground hover:text-foreground"
      }`}
      style={active ? { background: colorBg, color } : undefined}
    >
      <Icon className="h-4 w-4" style={active ? { color } : undefined} />
      {label}
    </button>
  );
}
