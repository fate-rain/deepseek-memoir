import js from '@eslint/js'
import globals from 'globals'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'
import tseslint from 'typescript-eslint'
import { defineConfig, globalIgnores } from 'eslint/config'

export default defineConfig([
  globalIgnores(['dist']),
  {
    files: ['**/*.{ts,tsx}'],
    extends: [
      js.configs.recommended,
      tseslint.configs.recommended,
      reactHooks.configs.flat.recommended,
      reactRefresh.configs.vite,
    ],
    languageOptions: {
      globals: globals.browser,
    },
    rules: {
      // eslint-plugin-react-hooks v6+ 新增规则；当前代码里有若干 `useEffect(() => setState(...), [])`
      // 初始化模式合法但被新规则标 error，先降到 warn 不阻塞 CI，后续单独 PR 重构。
      'react-hooks/set-state-in-effect': 'warn',
      // 同 v6+ 新增；App.tsx 把 ref 整体传给 adapter（不是访问 .current）是合法 pattern，先 warn。
      'react-hooks/refs': 'warn',
    },
  },
  {
    // shadcn/ui 标准产物会同时导出 component + cva variants/常量，react-refresh 这条规则
    // 与 shadcn 生成代码天然冲突，社区通行做法就是给 ui/** 关闭。
    files: ['src/components/ui/**/*.{ts,tsx}'],
    rules: {
      'react-refresh/only-export-components': 'off',
    },
  },
])
