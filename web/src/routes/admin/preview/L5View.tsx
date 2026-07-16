/** L5 叙事画像查看：core / dynamic / full 三份文本用 tabs 切换，markdown 渲染。 */
import { useMemo, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

import { fetchL5, type L5Preview } from "../api";
import { ErrorState, Loading } from "../components";
import { useAsync } from "../useAsync";

const PROSE =
  "prose prose-invert prose-sm max-w-none break-words [&_p]:my-1.5 [&_ul]:my-1.5 [&_ol]:my-1.5 [&_li]:my-0.5 [&_h1]:mt-4 [&_h2]:mt-4 [&_h3]:mt-3 [&_pre]:my-2 [&_pre]:bg-black/40 [&_pre]:rounded-md [&_pre]:p-3 [&_code]:text-[0.85em]";

function Md({ text }: { text: string | null }) {
  if (!text) {
    return <div className="py-8 text-center text-xs text-muted-foreground">该文件不存在</div>;
  }
  return (
    <div className={PROSE}>
      <ReactMarkdown remarkPlugins={[remarkGfm]}>{text}</ReactMarkdown>
    </div>
  );
}

export function L5View({ persona }: { persona: string }) {
  const { data, error, loading, reload } = useAsync<L5Preview>(() => fetchL5(persona), [persona]);

  // 默认选中第一个非空的 tab（core → dynamic → full）。
  const initial = useMemo(() => {
    if (!data) return "core";
    if (data.core) return "core";
    if (data.dynamic) return "dynamic";
    return "full";
  }, [data]);
  const [tab, setTab] = useState<string | null>(null);
  const active = tab ?? initial;

  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (loading && !data) return <Loading />;
  if (!data) return null;

  return (
    <Tabs value={active} onValueChange={setTab} className="flex h-full flex-col">
      <TabsList className="shrink-0 self-start">
        <TabsTrigger value="core">core（稳定画像）</TabsTrigger>
        <TabsTrigger value="dynamic">dynamic（近期动态）</TabsTrigger>
        <TabsTrigger value="full">full（合并）</TabsTrigger>
      </TabsList>
      <div className="mt-3 min-h-0 flex-1 overflow-auto">
        <TabsContent value="core" className="mt-0">
          <Md text={data.core} />
        </TabsContent>
        <TabsContent value="dynamic" className="mt-0">
          <Md text={data.dynamic} />
        </TabsContent>
        <TabsContent value="full" className="mt-0">
          <Md text={data.full} />
        </TabsContent>
      </div>
    </Tabs>
  );
}
