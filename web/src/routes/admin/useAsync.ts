/** 极简数据请求 hook：收口各 admin tab 重复的 loading / error / reload 样板。
 *
 * 不引第三方（无 react-query）：项目体量小，一个受控的 useEffect + 请求序号
 * 心智模型足够，也避免给「数据不离机」的本地工具加无谓依赖。
 */
import { useCallback, useEffect, useRef, useState } from "react";

interface State<T> {
  data: T | null;
  error: string | null;
  loading: boolean;
}

export interface AsyncState<T> extends State<T> {
  /** 手动重新拉取（如「刷新」按钮）。 */
  reload: () => void;
}

/**
 * @param fn   返回 Promise 的取数函数；调用方用 deps 声明何时重拉。
 * @param deps 触发重拉的依赖数组（如 [persona]）。
 */
export function useAsync<T>(fn: () => Promise<T>, deps: unknown[]): AsyncState<T> {
  const [state, setState] = useState<State<T>>({ data: null, error: null, loading: true });
  const [tick, setTick] = useState(0);

  // 请求序号：persona 快速切换时丢弃过期响应，避免结果错位。
  const reqId = useRef(0);

  useEffect(() => {
    const id = ++reqId.current;
    // 进入请求态——这是 useAsync 的本职，set-state-in-effect 即预期行为。
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setState((s) => ({ ...s, loading: true, error: null }));
    fn()
      .then((d) => {
        if (id === reqId.current) setState({ data: d, error: null, loading: false });
      })
      .catch((e: unknown) => {
        if (id === reqId.current) {
          setState((s) => ({
            ...s,
            error: e instanceof Error ? e.message : String(e),
            loading: false,
          }));
        }
      });
    // fn 每次 render 重建，故只跟 deps + tick；exhaustive-deps 在此关闭是有意为之。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);

  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { ...state, reload };
}
