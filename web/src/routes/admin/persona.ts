/** Admin 全局 persona 选择上下文。
 *
 * dataset / runs / evals 三个 tab 共享「当前正在查看 / 操作哪个 persona」。
 * 选择项由 header 的下拉驱动，存进 localStorage 跨刷新保留。
 * context + hook 单独成文件（无 JSX），避免 react-refresh/only-export-components。
 */
import { createContext, useContext } from "react";

import type { PersonaView } from "@/auth/api";

export interface PersonaContextValue {
  /** 当前选中的 persona id。 */
  persona: string;
  /** 切换 persona（header 下拉调用）。 */
  setPersona: (id: string) => void;
  /** 全部可选 persona。 */
  personas: PersonaView[];
}

export const PersonaContext = createContext<PersonaContextValue | null>(null);

export function usePersona(): PersonaContextValue {
  const ctx = useContext(PersonaContext);
  if (!ctx) throw new Error("usePersona() 必须在 <Admin> 的 PersonaProvider 内使用");
  return ctx;
}

const STORAGE_KEY = "weflow.admin.persona";

export function loadStoredPersona(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(STORAGE_KEY);
}

export function storePersona(id: string): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(STORAGE_KEY, id);
}
