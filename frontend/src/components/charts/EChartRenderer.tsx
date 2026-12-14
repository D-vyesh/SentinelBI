/**
 * Purpose:
 *   Reusable React 19 wrapper around Apache ECharts 6 with automatic container resizing
 *   and imperative PNG export support.
 *
 * Responsibilities:
 *   - Initializes an ECharts instance on mount, binds a `ResizeObserver`, and disposes
 *     the instance cleanly on unmount.
 *   - Updates chart options via `notMerge: true` without re-creating the canvas instance.
 *   - Exposes `getPngDataUrl()` via `useImperativeHandle` for high-DPI executive PNG export.
 */
import { forwardRef, useEffect, useImperativeHandle, useRef } from "react";
import * as echarts from "echarts";
import type { EChartsOption } from "echarts";

import { cn } from "@/lib/utils";

export interface EChartRendererHandle {
  getPngDataUrl: () => string | null;
}

export interface EChartRendererProps {
  option: EChartsOption;
  className?: string;
  height?: number | string;
  ariaLabel?: string;
}

export const EChartRenderer = forwardRef<
  EChartRendererHandle,
  EChartRendererProps
>(function EChartRenderer(
  {
    option,
    className,
    height = 300,
    ariaLabel = "SentinelBI interactive chart",
  },
  ref,
): React.ReactElement {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);

  useImperativeHandle(
    ref,
    () => ({
      getPngDataUrl: () => {
        if (!chartRef.current) return null;
        return chartRef.current.getDataURL({
          type: "png",
          pixelRatio: 2,
          backgroundColor: "#ffffff",
        });
      },
    }),
    [],
  );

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
      aria-label={ariaLabel}
    />
  );
});
