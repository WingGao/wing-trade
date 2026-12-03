import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { api } from '../api/client'
import type { Account, AccountCreatePayload, AccountUpdatePayload, Currency } from '../api/types'
import { useAuthStore } from './auth'

const STORAGE_PREFIX = 'wing_trade_active_account:'

/** 加载账户列表时用于解析目标活跃账户的可选提示参数。 */
export interface LoadAccountsOptions {
  /** 来自 URL 的目标账户 ID，若有效则优先选中。 */
  preferredAccountId?: string | null
  /** 裸路径进入个股详情页时按市场推断的期望币种。 */
  preferredCurrency?: Currency | null
  /** 选中账户后是否写入 localStorage（路由被动同步传 false，避免跨标签页覆写默认偏好）。 */
  persistSelection?: boolean
}

/** 切换活跃账户时的可选配置。 */
export interface SetActiveAccountOptions {
  /** 是否将本次选择持久化到浏览器 localStorage，默认为 true。 */
  persist?: boolean
}

export const useAccountsStore = defineStore('accounts', () => {
  const auth = useAuthStore()
  const accounts = ref<Account[]>([])
  const activeAccountId = ref('')
  const loading = ref(false)
  const loadedUserId = ref('')
  let inFlightPromise: Promise<Account[]> | null = null
  let inFlightUserId = ''

  const activeAccount = computed<Account | null>(
    () => accounts.value.find((item) => item.id === activeAccountId.value) ?? null,
  )

  /** 返回按当前有效用户（本人或管理员代管目标）隔离的本地存储键名。 */
  function storageKey(): string {
    return `${STORAGE_PREFIX}${auth.effectiveUserId || 'anonymous'}`
  }

  /** 安全读取本地持久化的上次选中账户 ID。 */
  function readStoredAccountId(): string {
    try {
      return window.localStorage.getItem(storageKey()) ?? ''
    } catch {
      return ''
    }
  }

  /** 将当前选中的账户 ID 持久化到浏览器本地存储。 */
  function persistAccountId(accountId: string): void {
    try {
      if (accountId) window.localStorage.setItem(storageKey(), accountId)
      else window.localStorage.removeItem(storageKey())
    } catch {
      // 隐私模式或存储受限时忽略持久化失败。
    }
  }

  /** 判断指定账户 ID 是否存在于当前用户的有效账户列表中。 */
  function hasAccount(accountId?: string | null, list: Account[] = accounts.value): boolean {
    const normalized = accountId?.trim() ?? ''
    if (!normalized) return false
    return list.some((item) => item.id === normalized)
  }

  /** 按币种提示、当前内存值、localStorage 与 CNY 优先规则解析默认有效账户 ID。 */
  function resolveDefaultAccountId(
    preferredCurrency?: Currency | null,
    list: Account[] = accounts.value,
  ): string {
    if (!list.length) return ''
    const stored = readStoredAccountId()
    if (preferredCurrency) {
      const currentMatched = list.find(
        (item) => item.id === activeAccountId.value && item.currency === preferredCurrency,
      )
      if (currentMatched) return currentMatched.id
      const storedMatched = list.find(
        (item) => item.id === stored && item.currency === preferredCurrency,
      )
      if (storedMatched) return storedMatched.id
      const currencyMatched = list.find((item) => item.currency === preferredCurrency)
      if (currencyMatched) return currencyMatched.id
    }
    if (list.some((item) => item.id === activeAccountId.value)) {
      return activeAccountId.value
    }
    if (list.some((item) => item.id === stored)) {
      return stored
    }
    return list.find((item) => item.currency === 'CNY')?.id ?? list[0]?.id ?? ''
  }

  /** 根据可选 URL 提示与默认规则对齐当前活跃账户。 */
  function applyResolvedAccount(list: Account[], options?: LoadAccountsOptions): void {
    const preferredId = options?.preferredAccountId?.trim() ?? ''
    if (preferredId && hasAccount(preferredId, list)) {
      activeAccountId.value = preferredId
      if (options?.persistSelection === true) {
        persistAccountId(preferredId)
      }
      return
    }
    if (!options?.preferredCurrency && hasAccount(activeAccountId.value, list)) {
      return
    }
    const nextId = resolveDefaultAccountId(options?.preferredCurrency, list)
    activeAccountId.value = nextId
    if (options?.persistSelection !== false) {
      persistAccountId(nextId)
    }
  }

  /** 加载当前有效用户的全部资金账户（带单飞去重），并确保 activeAccountId 指向有效账户。 */
  async function loadAccounts(force = false, options?: LoadAccountsOptions): Promise<Account[]> {
    const userId = auth.effectiveUserId
    if (!force && loadedUserId.value === userId && accounts.value.length > 0) {
      if (options) {
        applyResolvedAccount(accounts.value, options)
      }
      return accounts.value
    }
    if (!force && inFlightPromise && inFlightUserId === userId) {
      const sharedResult = await inFlightPromise
      if (auth.effectiveUserId === userId && options) {
        applyResolvedAccount(sharedResult, options)
      }
      return sharedResult
    }
    if (loadedUserId.value !== userId) {
      accounts.value = []
      activeAccountId.value = ''
    }
    loading.value = true
    let currentPromise: Promise<Account[]> | null = null
    currentPromise = (async () => {
      try {
        const result = await api.accounts()
        if (auth.effectiveUserId !== userId) {
          return accounts.value
        }
        accounts.value = result
        loadedUserId.value = userId
        applyResolvedAccount(result, options)
        return result
      } finally {
        if (inFlightPromise === currentPromise) {
          inFlightPromise = null
          inFlightUserId = ''
        }
        loading.value = false
      }
    })()
    inFlightPromise = currentPromise
    inFlightUserId = userId
    return currentPromise
  }

  /** 切换全局当前活跃账户，可按需控制是否持久化到 localStorage。 */
  function setActiveAccount(accountId: string, options: SetActiveAccountOptions = {}): boolean {
    const normalized = accountId.trim()
    if (!normalized || !accounts.value.some((item) => item.id === normalized)) return false
    activeAccountId.value = normalized
    if (options.persist !== false) {
      persistAccountId(normalized)
    }
    return true
  }

  /** 创建新的资金账户（CNY 或 USD），并将其设为当前活跃账户。 */
  async function createAccount(payload: AccountCreatePayload): Promise<Account> {
    const body: Record<string, unknown> = {
      name: payload.name.trim(),
      currency: payload.currency,
      broker: payload.broker?.trim() || null,
    }
    if (payload.currency === 'CNY') {
      if (payload.commissionRate !== undefined) body.commissionRate = payload.commissionRate
      if (payload.commissionMin !== undefined) body.commissionMin = payload.commissionMin
      if (payload.commissionSide !== undefined) body.commissionSide = payload.commissionSide
      if (payload.stampDutyRate !== undefined) body.stampDutyRate = payload.stampDutyRate
      if (payload.stampDutySide !== undefined) body.stampDutySide = payload.stampDutySide
    }
    const created = await api.createAccount(body)
    accounts.value = [...accounts.value, created]
    activeAccountId.value = created.id
    persistAccountId(created.id)
    return created
  }

  /** 更新已有资金账户的名称、券商或 CNY 费率配置，并同步更新本地账户缓存。 */
  async function updateAccount(accountId: string, payload: AccountUpdatePayload): Promise<Account> {
    const body: Record<string, unknown> = {}
    if (payload.name !== undefined) body.name = payload.name.trim()
    if (payload.broker !== undefined) body.broker = payload.broker?.trim() || null
    if (payload.commissionRate !== undefined) body.commissionRate = payload.commissionRate
    if (payload.commissionMin !== undefined) body.commissionMin = payload.commissionMin
    if (payload.commissionSide !== undefined) body.commissionSide = payload.commissionSide
    if (payload.stampDutyRate !== undefined) body.stampDutyRate = payload.stampDutyRate
    if (payload.stampDutySide !== undefined) body.stampDutySide = payload.stampDutySide

    const updated = await api.updateAccount(accountId, body)
    accounts.value = accounts.value.map((item) => (item.id === updated.id ? updated : item))
    return updated
  }

  /** 退出登录或切换用户时清空内存中的账户缓存与在途请求标记。 */
  function reset(): void {
    accounts.value = []
    activeAccountId.value = ''
    loadedUserId.value = ''
    inFlightPromise = null
    inFlightUserId = ''
  }

  return {
    accounts,
    activeAccountId,
    activeAccount,
    loading,
    hasAccount,
    resolveDefaultAccountId,
    loadAccounts,
    setActiveAccount,
    createAccount,
    updateAccount,
    reset,
  }
})
