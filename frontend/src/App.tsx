import type { EChartsOption } from "echarts";
import { ShieldCheck, Database, Activity, Sparkles } from "lucide-react";

import { EChartRenderer } from "@/components/charts/EChartRenderer";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

const SAMPLE_OPTION: EChartsOption = {
  tooltip: { trigger: "axis" },
  grid: { left: 48, right: 24, top: 24, bottom: 28 },
  xAxis: {
    type: "category",
    data: ["Phase 0", "Phase 1", "Phase 2", "Phase 3", "Phase 4"],
  },
  yAxis: {
    type: "value",
    name: "Readiness %",
    max: 100,
  },
  series: [
    {
      name: "Milestone Progress",
      type: "bar",
      data: [100, 0, 0, 0, 0],
      itemStyle: { color: "#1d4ed8", borderRadius: [4, 4, 0, 0] },
    },
  ],
};

export function App(): React.ReactElement {
  return (
    <div className="min-h-screen bg-background text-foreground">
      <header className="border-b border-border bg-card">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-4">
          <div className="flex items-center gap-3">
            <ShieldCheck className="h-6 w-6 text-primary" aria-hidden="true" />
            <div>
              <h1 className="text-lg font-semibold tracking-tight">
                SentinelBI Executive Cockpit
              </h1>
              <p className="text-xs text-muted-foreground">
                Governed Conversational BI &amp; FinOps Analytics Platform
              </p>
            </div>
          </div>
          <Badge variant="success">Phase 0 Scaffold Ready</Badge>
        </div>
      </header>

      <main className="mx-auto grid max-w-6xl gap-6 px-6 py-8 md:grid-cols-3">
        <Card className="md:col-span-2">
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Activity className="h-4 w-4 text-primary" aria-hidden="true" />
              Inspectable BI Answer Card Preview
            </CardTitle>
            <CardDescription>
              React 19, strict TypeScript, Tailwind CSS v4, shadcn/ui, and
              ResizeObserver-managed Apache ECharts.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <Tabs defaultValue="viz">
              <TabsList>
                <TabsTrigger value="viz">Visualization / Table</TabsTrigger>
                <TabsTrigger value="sql">Verified SQL &amp; FinOps Diff</TabsTrigger>
                <TabsTrigger value="trace">Reasoning Trace</TabsTrigger>
                <TabsTrigger value="audit">Audit Hash Receipt</TabsTrigger>
              </TabsList>
              <TabsContent value="viz">
                <EChartRenderer option={SAMPLE_OPTION} height={240} />
              </TabsContent>
              <TabsContent value="sql">
                <pre className="rounded-md bg-muted p-4 text-xs">
                  -- SQLGlot AST allowlist &amp; SARGable rewrites land in Phase 2
                </pre>
              </TabsContent>
              <TabsContent value="trace">
                <p className="text-sm text-muted-foreground">
                  LangGraph StateGraph + FastAPI native SSE streaming land in Phase 3.
                </p>
              </TabsContent>
              <TabsContent value="audit">
                <p className="text-sm text-muted-foreground">
                  Tamper-evident HMAC-SHA256 ledger verification lands in Phase 1–2.
                </p>
              </TabsContent>
            </Tabs>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Database className="h-4 w-4 text-primary" aria-hidden="true" />
              Platform Invariants
            </CardTitle>
            <CardDescription>Verified Phase 0 baseline</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <div className="flex items-center justify-between">
              <span>API Runtime</span>
              <Badge variant="outline">FastAPI 0.135+</Badge>
            </div>
            <div className="flex items-center justify-between">
              <span>Warehouse</span>
              <Badge variant="outline">Postgres 18 + pgvector</Badge>
            </div>
            <div className="flex items-center justify-between">
              <span>Semantic Cache</span>
              <Badge variant="outline">Redis 8 + RedisVL</Badge>
            </div>
            <div className="flex items-center justify-between">
              <span>Lakehouse</span>
              <Badge variant="outline">DuckDB 2.0 + PyIceberg</Badge>
            </div>
            <div className="mt-4 flex items-center gap-2 rounded-md bg-muted p-3 text-xs text-muted-foreground">
              <Sparkles className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
              Ready for Phase 1 database schema, FORCE RLS, and warehouse seeding.
            </div>
          </CardContent>
        </Card>
      </main>
    </div>
  );
}

export default App;
