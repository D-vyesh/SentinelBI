/**
 * Purpose:
 *   Reusable React 19 wrapper around Apache ECharts with automatic container resizing.
 *
 * Responsibilities:
 *   - Initializes an ECharts instance on mount, binds a `ResizeObserver`, and disposes
 *     the instance cleanly on unmount.
 *   - Updates chart options via `notMerge: true` without re-creating the canvas instance.
 *
 * Dependencies:
 *   - `echarts` and `@/lib/utils.cn`.
 */
import { useEffect, useRef } from "react";
import * as echarts from "echarts";
import type { EChartsOption } from "echarts";

import { cn } from "@/lib/utils";

export interface EChartRendererProps {
  option: EChartsOption;
  className?: string;
  height?: number | string;
}

export function EChartRenderer({
  option,
  className,
  height = 280,
}: EChartRendererProps): React.ReactElement {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);

  // Separate mount/resize lifecycle from option updates so changing `option` never
  // tears down and re-initializes the underlying ECharts canvas instance.
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const instance = echarts.init(el);
    chartRef.current = instance;

    const observer = new ResizeObserver(() => {
      instance.resize();
    });
    observer.observe(el);

    return () => {
      observer.disconnect();
      instance.dispose();
      chartRef.current = null;
    };
  }, []);

  useEffect(() => {
    chartRef.current?.setOption(option, { notMerge: true });
  }, [option]);

  return (
    <div
      ref={containerRef}
      className={cn("w-full", className)}
      style={{ height }}
      role="img"
      aria-label="SentinelBI interactive chart"
    />
  );
}
