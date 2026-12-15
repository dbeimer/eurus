import { IS_DARK } from '../constants/themes'

// Glass theme is the only theme; this hook stays as a tiny shim so existing
// callers can keep reading `isDark` without churn.
export function useTheme() {
  return { isDark: IS_DARK }
}
