/** 回复助手的「思考执行过程」渲染：把有序的 reasoning / tool 片段渲染成
 * 可折叠思考块 + 工具徽章。复用顾问同款展示块（blocks.tsx），但不依赖 assistant-ui。
 */

import type { FC } from "react";
import { ReasoningBlock, ToolCallBlock } from "./blocks";

/** 过程片段：按到达顺序排列的思考段 / 工具调用。 */
export type TracePart =
  | { type: "reasoning"; text: string }
  | {
      type: "tool";
      id: string;
      name: string;
      args?: Record<string, unknown>;
      result?: unknown;
    };

export const ProcessTrace: FC<{ parts: TracePart[]; running: boolean }> = ({
  parts,
  running,
}) => {
  if (parts.length === 0) return null;
  return (
    <div className="w-full min-w-0">
      {parts.map((p, i) => {
        if (p.type === "reasoning") {
          const isLast = i === parts.length - 1;
          return <ReasoningBlock key={`r-${i}`} text={p.text} running={running && isLast} />;
        }
        return (
          <ToolCallBlock
            key={`t-${p.id || i}`}
            part={{
              type: "tool-call",
              toolCallId: p.id,
              toolName: p.name,
              args: p.args,
              result: p.result,
            }}
          />
        );
      })}
    </div>
  );
};
