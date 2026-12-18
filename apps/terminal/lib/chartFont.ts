import type { IChartApi } from "lightweight-charts";

export const CHART_FONT = "'JetBrains Mono', ui-monospace, Menlo, Consolas, monospace";

/** Canvas text does not repaint when a web font arrives: load it, then make the chart measure and draw again. */
export function applyChartFont(chart: IChartApi): () => void {
  let alive = true;
  void document.fonts?.load("10px 'JetBrains Mono'", "0aЯ").then(() => {
    if (!alive) return;
    chart.applyOptions({ layout: { fontFamily: "monospace" } });
    chart.applyOptions({ layout: { fontFamily: CHART_FONT } });
  }).catch(() => undefined);
  return () => { alive = false; };
}
