import { useCallback, useState } from "react";
import { AlertTriangle, Check, Copy, Eye, Telescope, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { ProcessTrace, type TracePart } from "@/components/trace/ProcessTrace";
import type { ChatRoute, SceneAnalysis } from "@/types";

export type AnalysisState = {
  loading: boolean;
  data: { analysis: SceneAnalysis; routes: ChatRoute[] } | null;
  /** 加载中实时透出的思考 / 取证过程（内存态）。 */
  trace?: TracePart[];
};

/** 全场景深度分析面板：判读 + 可选聊天路线（选中后影响后续候选与军师主线）。 */
export function SceneAnalysisPanel({
  state,
  activeRouteId,
  onSelect,
  onDismiss,
}: {
  state: AnalysisState;
  activeRouteId: string | null;
  onSelect: (route: ChatRoute) => void;
  onDismiss: () => void;
}) {
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const onCopy = useCallback(async (text: string, id: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(id);
      setTimeout(() => setCopiedId((cur) => (cur === id ? null : cur)), 1500);
    } catch {
      /* 剪贴板不可用时静默 */
    }
  }, []);

  if (state.loading) {
    return (
      <Card className="border-primary/30 bg-primary/5">
        <CardContent className="flex flex-col gap-2 p-4">
          <div className="flex items-center gap-2 text-sm text-muted-foreground">
            <Telescope className="size-4 animate-pulse text-primary" />
            正在做全场景深度分析（取证 + 思考，约十几秒）…
          </div>
          {state.trace && state.trace.length > 0 && (
            <ProcessTrace parts={state.trace} running />
          )}
        </CardContent>
      </Card>
    );
  }

  if (!state.data) return null;
  const { analysis, routes } = state.data;

  return (
    <Card className="border-primary/30 bg-primary/5">
      <CardContent className="flex flex-col gap-3 p-4">
        <div className="flex items-center gap-2">
          <Telescope className="size-4 shrink-0 text-primary" />
          <span className="text-[11px] font-medium uppercase tracking-wide text-primary">
            全场景分析
          </span>
          <button
            type="button"
            onClick={onDismiss}
            className="ml-auto flex size-6 items-center justify-center rounded text-muted-foreground hover:bg-muted hover:text-foreground"
            aria-label="收起分析"
          >
            <X className="size-3.5" />
          </button>
        </div>

        {analysis.read && (
          <p className="whitespace-pre-wrap text-sm leading-relaxed">{analysis.read}</p>
        )}

        {analysis.signals.length > 0 && (
          <div className="flex flex-col gap-1">
            <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
              <Eye className="size-3" /> 依据
            </div>
            <ul className="flex flex-col gap-0.5">
              {analysis.signals.map((s, i) => (
                <li key={i} className="text-xs leading-relaxed text-muted-foreground">
                  · {s}
                </li>
              ))}
            </ul>
          </div>
        )}

        {analysis.pitfalls.length > 0 && (
          <div className="flex flex-col gap-1">
            <div className="flex items-center gap-1.5 text-[11px] text-amber-300/90">
              <AlertTriangle className="size-3" /> 别踩
            </div>
            <ul className="flex flex-col gap-0.5">
              {analysis.pitfalls.map((p, i) => (
                <li key={i} className="text-xs leading-relaxed text-amber-200/80">
                  · {p}
                </li>
              ))}
            </ul>
          </div>
        )}

        {routes.length === 0 ? (
          <p className="text-xs text-muted-foreground">这次没给出可选路线</p>
        ) : (
          <div className="flex flex-col gap-2">
            <div className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
              可选聊天路线
            </div>
            {routes.map((r) => {
              const selected = r.id === activeRouteId;
              return (
                <div
                  key={r.id}
                  className={`rounded-md border p-3 transition ${
                    selected
                      ? "border-primary bg-primary/10"
                      : "border-border hover:border-primary/50"
                  }`}
                >
                  <div className="flex items-center gap-2">
                    <Badge variant={selected ? "default" : "secondary"}>{r.title}</Badge>
                    <Button
                      variant={selected ? "default" : "outline"}
                      size="sm"
                      className="ml-auto h-7 gap-1 px-2 text-xs"
                      onClick={() => onSelect(r)}
                    >
                      {selected ? (
                        <>
                          <Check className="size-3.5" /> 已选中
                        </>
                      ) : (
                        "选这条"
                      )}
                    </Button>
                  </div>
                  {r.direction && (
                    <p className="mt-1.5 text-sm leading-relaxed">{r.direction}</p>
                  )}
                  <div className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[11px] text-muted-foreground">
                    {r.why && <span>适合：{r.why}</span>}
                    {r.risk && <span className="text-amber-200/70">风险：{r.risk}</span>}
                  </div>
                  {r.sample && (
                    <div className="mt-2 flex items-start justify-between gap-2 rounded bg-muted/50 px-2.5 py-1.5">
                      <p className="min-w-0 whitespace-pre-wrap text-sm leading-relaxed">
                        {r.sample}
                      </p>
                      <Button
                        variant="ghost"
                        size="sm"
                        className="h-6 shrink-0 gap-1 px-1.5 text-[11px] text-muted-foreground"
                        onClick={() => void onCopy(r.sample!, r.id)}
                      >
                        {copiedId === r.id ? (
                          <Check className="size-3" />
                        ) : (
                          <Copy className="size-3" />
                        )}
                      </Button>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
