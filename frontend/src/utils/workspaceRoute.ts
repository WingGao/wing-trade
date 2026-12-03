/** 工作台可随管理员代管与账户上下文复用路径前缀的业务子路径列表。 */
const WORKSPACE_PREFIXES = ['/dashboard', '/trades', '/analytics', '/security/']

/** 解析后的工作台路径结构，拆出代管用户、账户 ID 与规范业务路径。 */
export interface ParsedWorkspacePath {
  actingUserId: string | null
  accountId: string | null
  businessPath: string
}

/** 生成浏览器标签页标题时的可选上下文参数。 */
export interface DocumentTitleOptions {
  actingUserLabel?: string | null
  accountName?: string | null
  includeAccount?: boolean
}

/** 对单个 URL 路径段执行容错解码，避免非法百分号编码导致运行时异常。 */
function safeDecodeSegment(segment: string): string {
  try {
    return decodeURIComponent(segment)
  } catch {
    return segment
  }
}

/** 判断规范路径是否属于支持代管前缀与账户前缀的工作台业务路径。 */
export function isWorkspaceBusinessPath(path: string): boolean {
  return WORKSPACE_PREFIXES.some((prefix) =>
    prefix.endsWith('/') ? path.startsWith(prefix) : path === prefix || path.startsWith(`${prefix}/`),
  )
}

/** 解析工作台路径中的 /u/:userId 代管前缀、/a/:accountId 账户前缀与规范业务子路径。 */
export function parseWorkspacePath(path: string): ParsedWorkspacePath {
  let rest = path || '/'
  let actingUserId: string | null = null
  let accountId: string | null = null

  const actingMatch = /^\/u\/([^/]+)(\/.*)?$/.exec(rest)
  if (actingMatch) {
    actingUserId = safeDecodeSegment(actingMatch[1]).trim() || null
    rest = actingMatch[2] ?? ''
  }

  const accountMatch = /^\/a\/([^/]+)(\/.*)?$/.exec(rest)
  if (accountMatch) {
    accountId = safeDecodeSegment(accountMatch[1]).trim() || null
    rest = accountMatch[2] ?? ''
  }

  if ((actingUserId || accountId) && (!rest || rest === '/')) {
    return {
      actingUserId,
      accountId,
      businessPath: '/dashboard',
    }
  }

  return {
    actingUserId,
    accountId,
    businessPath: rest || '/',
  }
}

/** 仅剥离 URL 路径中的 /u/:userId 代管前缀（保留后续 /a/:accountId 与业务路径）。 */
export function stripActingPrefix(path: string): string {
  const match = /^\/u\/[^/]+(\/.*)?$/.exec(path)
  if (!match) return path || '/'
  return match[1] && match[1].length > 0 ? match[1] : '/dashboard'
}

/** 同时剥离 URL 路径中的 /u/:userId 与 /a/:accountId 前缀，返回规范业务路径以便导航高亮与标题判定。 */
export function stripWorkspacePrefixes(path: string): string {
  return parseWorkspacePath(path).businessPath
}

/** 根据当前代管视角与活跃账户 ID，拼接完整的规范工作台业务路径。 */
export function buildWorkspacePath(
  path: string,
  actingUserId?: string | null,
  accountId?: string | null,
): string {
  const normalized = stripWorkspacePrefixes(path)
  if (!isWorkspaceBusinessPath(normalized)) {
    return normalized
  }
  const targetUserId = actingUserId?.trim() ?? ''
  const targetAccountId = accountId?.trim() ?? ''
  const userPrefix = targetUserId ? `/u/${encodeURIComponent(targetUserId)}` : ''
  const accountPrefix = targetAccountId ? `/a/${encodeURIComponent(targetAccountId)}` : ''
  return `${userPrefix}${accountPrefix}${normalized}`
}

/** 根据页面基础标题、代管用户与当前账户名格式化浏览器标签页标题。 */
export function formatDocumentTitle(baseTitle: string, options: DocumentTitleOptions = {}): string {
  const title = baseTitle.trim() || '交易账本'
  const userLabel = options.actingUserLabel?.trim() ?? ''
  const accountLabel = options.includeAccount ? (options.accountName?.trim() ?? '') : ''
  const badges = [userLabel, accountLabel].filter(Boolean)
  if (badges.length > 0) {
    return `[${badges.join(' · ')}] ${title} - 交易账本`
  }
  return `${title} - 交易账本`
}
