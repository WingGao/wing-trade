/** 工作台可随管理员代管视角复用 /u/:userId 前缀的业务子路径列表。 */
const WORKSPACE_PREFIXES = ['/dashboard', '/trades', '/analytics', '/security/']

/** 判断规范路径是否属于支持管理员代管前缀的工作台业务路径。 */
export function isWorkspaceBusinessPath(path: string): boolean {
  return WORKSPACE_PREFIXES.some((prefix) =>
    prefix.endsWith('/') ? path.startsWith(prefix) : path === prefix || path.startsWith(`${prefix}/`),
  )
}

/** 剥离 URL 路径中的 /u/:userId 代管前缀，返回规范业务路径以便导航高亮与标题判定。 */
export function stripActingPrefix(path: string): string {
  const match = /^\/u\/[^/]+(\/.*)?$/.exec(path)
  if (!match) return path || '/'
  return match[1] && match[1].length > 0 ? match[1] : '/dashboard'
}

/** 根据当前是否处于管理员代管视角，拼接带或不带 /u/:userId 前缀的目标路径。 */
export function buildWorkspacePath(path: string, actingUserId?: string | null): string {
  const normalized = stripActingPrefix(path)
  const targetId = actingUserId?.trim()
  if (!targetId || !isWorkspaceBusinessPath(normalized)) {
    return normalized
  }
  return `/u/${encodeURIComponent(targetId)}${normalized}`
}
