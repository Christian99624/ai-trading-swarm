/** Pixel mark of the swarm: a 5×5 dot pattern, drawn in SVG so it stays crisp at any size. */
const DOTS = [[0, 0], [2, 0], [4, 0], [1, 1], [3, 1], [0, 2], [2, 2], [4, 2], [1, 3], [3, 3], [0, 4], [2, 4], [4, 4]];

export function SwarmMark({ size = 26 }: { size?: number }) {
  return (
    <svg width={size} height={size * 0.86} viewBox="0 0 30 26" aria-hidden>
      {DOTS.map(([x, y]) => <rect key={`${x}${y}`} x={x * 6} y={y * 5.2} width={5} height={4.2} fill="currentColor" />)}
    </svg>
  );
}

/** Page heading: a small breadcrumb, a bold title with a grey tail, optional controls on the right. */
export function PageHero({ crumb, title, tail, children }: {
  index?: string; crumb: string; title: string; tail?: string; children?: React.ReactNode;
}) {
  return (
    <div className="px-6 pt-5 pb-1 max-md:px-3 max-md:pt-3">
      <div className="text-[11px] text-dim font-semibold tracking-[.02em]">{crumb.toLowerCase().replace(/ \/ /g, " · ")}</div>
      <div className="flex items-end justify-between gap-4 mt-1 max-md:flex-col max-md:items-start max-md:gap-2">
        <h1 className="text-[26px] font-extrabold tracking-[-0.03em] leading-tight max-md:text-[20px]">
          {title}{tail && <span className="text-[#b5bccb] font-bold max-md:hidden">{tail}</span>}
        </h1>
        {children && <div className="flex items-end gap-6 max-md:flex-wrap max-md:gap-2 max-md:max-w-full max-md:overflow-x-auto">{children}</div>}
      </div>
    </div>
  );
}
