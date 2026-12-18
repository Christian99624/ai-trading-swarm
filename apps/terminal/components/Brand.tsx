/** Pixel mark of the swarm: a 5×5 dot pattern, drawn in SVG so it stays crisp at any size. */
const DOTS = [[0, 0], [2, 0], [4, 0], [1, 1], [3, 1], [0, 2], [2, 2], [4, 2], [1, 3], [3, 3], [0, 4], [2, 4], [4, 4]];

export function SwarmMark({ size = 26 }: { size?: number }) {
  return (
    <svg width={size} height={size * 0.86} viewBox="0 0 30 26" aria-hidden>
      {DOTS.map(([x, y]) => <rect key={`${x}${y}`} x={x * 6} y={y * 5.2} width={5} height={4.2} fill="currentColor" />)}
    </svg>
  );
}

/** Page heading in the Mono Scan style: breadcrumb, a large light title with a grey tail, a roman index on the right. */
export function PageHero({ index, crumb, title, tail, children }: {
  index: string; crumb: string; title: string; tail?: string; children?: React.ReactNode;
}) {
  return (
    <div className="px-4 pt-4 pb-3 border-b border-line max-md:px-3">
      <div className="flex gap-10 text-[10.5px] text-dim mono max-md:gap-4">
        <span>// {index.replace(".", " / ")}</span><span>// {crumb}</span>
      </div>
      <div className="flex items-end justify-between gap-4 mt-1">
        <h1 className="text-[34px] font-light tracking-[-0.03em] leading-tight max-md:text-[24px]">
          {title}{tail && <span className="text-[#4a4a4a]">{tail}</span>}<span className="text-text">.</span>
        </h1>
        <div className="flex items-end gap-6">
          {children}
          <span className="text-[34px] font-light text-[#262626] tracking-[-0.02em] leading-tight max-md:hidden">{index}</span>
        </div>
      </div>
    </div>
  );
}
