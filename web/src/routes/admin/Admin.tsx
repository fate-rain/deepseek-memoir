import { Link } from "react-router-dom";
import {
  ArrowLeft,
  BarChart3,
  Database,
  History,
  KeyRound,
  ListChecks,
} from "lucide-react";

import { useAuth } from "@/auth/useAuth";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { TooltipProvider } from "@/components/ui/tooltip";

import AuthTab from "./AuthTab";
import DatasetTab from "./DatasetTab";
import RunsTab from "./RunsTab";
import LlmCallsTab from "./LlmCallsTab";
import EvalsTab from "./EvalsTab";

const TABS = [
  { key: "dataset", label: "数据集", icon: Database, hostOnly: false },
  { key: "runs", label: "运行", icon: History, hostOnly: false },
  { key: "llm-calls", label: "调用账本", icon: BarChart3, hostOnly: false },
  { key: "evals", label: "评估", icon: ListChecks, hostOnly: false },
  { key: "auth", label: "授权", icon: KeyRound, hostOnly: true },
] as const;

export default function Admin() {
  const { isHost } = useAuth();
  const tabs = TABS.filter((t) => !t.hostOnly || isHost);
  return (
    <TooltipProvider delayDuration={150}>
      <div className="flex h-full w-full flex-col overflow-hidden bg-background">
        <header className="flex flex-wrap items-center gap-3 border-b border-border bg-card/40 px-4 py-3 backdrop-blur">
          <Link
            to="/"
            className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-1 text-xs text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
          >
            <ArrowLeft className="size-3" />
            返回对话页
          </Link>
          <div className="flex items-baseline gap-2">
            <h1 className="text-sm font-semibold tracking-tight">deepseek-memoir</h1>
            <span className="text-xs text-muted-foreground">管理后台</span>
          </div>
        </header>

        <Tabs
          defaultValue="dataset"
          className="flex min-h-0 flex-1 flex-col"
        >
          <div className="border-b border-border bg-card/20 px-4 py-2">
            <TabsList className="h-9 bg-muted">
              {tabs.map((t) => {
                const Icon = t.icon;
                return (
                  <TabsTrigger
                    key={t.key}
                    value={t.key}
                    className="gap-1.5 text-xs data-[state=active]:bg-background"
                  >
                    <Icon className="size-3.5" />
                    {t.label}
                  </TabsTrigger>
                );
              })}
            </TabsList>
          </div>

          <main className="min-h-0 flex-1 overflow-auto px-4 py-4">
            <TabsContent value="dataset" className="mt-0">
              <DatasetTab />
            </TabsContent>
            <TabsContent value="runs" className="mt-0">
              <RunsTab />
            </TabsContent>
            <TabsContent value="llm-calls" className="mt-0">
              <LlmCallsTab />
            </TabsContent>
            <TabsContent value="evals" className="mt-0">
              <EvalsTab />
            </TabsContent>
            {isHost && (
              <TabsContent value="auth" className="mt-0">
                <AuthTab />
              </TabsContent>
            )}
          </main>
        </Tabs>
      </div>
    </TooltipProvider>
  );
}
